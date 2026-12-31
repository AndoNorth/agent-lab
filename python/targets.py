"""The repos a run may work on, and the working directories inside them.

A run names a target by id and may name a working directory. Everything else about the repo (code host project,
mirror, base branch) comes from the registry file, never from the client, so a request cannot point a run at an
arbitrary repo. The wrapper resolves the target when a run starts, and the runner resolves it again to clone.
"""

from __future__ import annotations

import os
import re
import string
from dataclasses import dataclass, field
from pathlib import Path

from ruamel.yaml import YAML

DEFAULT_FILE = Path(__file__).with_name("targets.yaml")
TARGET_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
# Project paths and mirror names are checked here because they end up in URLs and file paths.
PROJECT = re.compile(r"(?!\.+(/|$))[A-Za-z0-9._-]+(/(?!\.+(/|$))[A-Za-z0-9._-]+)*")
MIRROR = re.compile(r"[A-Za-z0-9._-]{1,80}")
WORKDIR_PART = re.compile(r"[A-Za-z0-9._@+-]+")
MAX_WORKDIR_CHARS = 200
KINDS = ("sandbox", "real")


class TargetError(ValueError):
    """An unknown target, an invalid working directory, or a registry file that is not valid."""


MR_PLACEHOLDERS = ("key", "number", "title", "type", "context")


@dataclass(frozen=True)
class MrFormat:
    """How a target's merge request title and the start of its body are written."""

    title: str
    body_prefix: str = ""
    # Used when neither the approved plan nor the issue's labels name a type or a context.
    default_type: str = ""
    default_context: str = ""
    # Issue label to type, for example bug to fix.
    label_types: tuple[tuple[str, str], ...] = ()
    # The contexts a title may name, read at load from the target repo's own list. Empty means any.
    contexts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    kind: str = "real"
    # The code host project path. Empty means the stack's own default project (the sandbox).
    project: str = ""
    base: str = ""
    # A bare mirror under the mirror root. Empty means clone from the stack's configured clone URL.
    mirror: str = ""
    workdirs: tuple[str, ...] = ()
    context: tuple[str, ...] = ()
    read_repos: tuple[str, ...] = ()
    write: bool = True
    # The pipeline a run on this target uses when the request names none. Empty means the pipelines' own default.
    pipeline: str = ""
    # Shell commands for a run to execute from the repo root before it hands back, in order. Recorded only: nothing runs them yet.
    verify: tuple[str, ...] = ()
    # Absent means the engine's own merge request title and body.
    mr: MrFormat | None = None

    def public(self) -> dict:
        """What the Start page needs. No project path or mirror name leaves the server."""
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "workdirs": list(self.workdirs),
            "write": self.write,
            **({"pipeline": self.pipeline} if self.pipeline else {}),
        }


@dataclass(frozen=True)
class Registry:
    targets: tuple[Target, ...] = field(default_factory=tuple)
    default: str = ""

    def get(self, target_id: str | None) -> Target:
        """The target for an id, or the default one when none is named."""
        wanted = target_id or self.default
        for t in self.targets:
            if t.id == wanted:
                return t
        raise TargetError(f"unknown target {wanted!r}")


def check_workdir(workdir: str | None) -> str:
    """A normalised relative path with no `..`, or an empty string for the repo root. Raises TargetError."""
    if workdir is None or workdir.strip() in ("", "."):
        return ""
    if len(workdir) > MAX_WORKDIR_CHARS or workdir.startswith(("/", "~")) or "\\" in workdir:
        raise TargetError("invalid workdir")
    parts = [p for p in workdir.strip("/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." or not WORKDIR_PART.fullmatch(p) for p in parts):
        raise TargetError("invalid workdir")
    return "/".join(parts)


def resolve_workdir(root: Path, workdir: str | None) -> Path:
    """The directory inside a checkout at `root`. It must exist, and a symlink may not lead out of the checkout."""
    rel = check_workdir(workdir)
    path = (root / rel).resolve()
    if path != root.resolve() and not path.is_relative_to(root.resolve()):
        raise TargetError("workdir leaves the repository")
    if not path.is_dir():
        raise TargetError(f"workdir {rel or '.'} does not exist in the repository")
    return path


def _check_template(tid: str, name: str, template: str) -> str:
    """The template itself, refused when it names anything but the known placeholders (no attributes, indexes or format specs)."""
    try:
        fields = list(string.Formatter().parse(template))
    except ValueError as err:
        raise TargetError(f"target {tid}: mr.{name} is not a valid template: {err}") from err
    for _, field_name, spec, conv in fields:
        if field_name is None:
            continue
        if field_name not in MR_PLACEHOLDERS or spec or conv:
            raise TargetError(
                f"target {tid}: mr.{name} uses {{{field_name}}}; "
                f"the placeholders are {', '.join('{' + p + '}' for p in MR_PLACEHOLDERS)}"
            )
    return template


def _contexts(tid: str, path: str, base_dir: Path | None) -> tuple[str, ...]:
    if not path:
        return ()
    if base_dir is None:
        raise TargetError(
            f"target {tid}: mr.contexts_file needs the registry to be loaded from a file"
        )
    file = (base_dir / path).resolve()
    try:
        lines = (line.split("#", 1)[0].strip() for line in file.read_text().splitlines())
        return tuple(line for line in lines if line)
    except OSError as err:
        raise TargetError(
            f"target {tid}: cannot read mr.contexts_file {path!r}: {err.strerror}"
        ) from err


def _mr(tid: str, raw: object, base_dir: Path | None) -> MrFormat | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw.get("title"):
        raise TargetError(f"target {tid}: mr needs a title template")
    title = _check_template(tid, "title", str(raw["title"]))
    body_prefix = _check_template(tid, "body_prefix", str(raw.get("body_prefix") or ""))
    contexts = _contexts(tid, str(raw.get("contexts_file") or ""), base_dir)
    default_type = str(raw.get("default_type") or "")
    default_context = str(raw.get("default_context") or "")
    if "{type}" in title and not default_type:
        raise TargetError(
            f"target {tid}: mr.default_type is needed because the title uses {{type}}"
        )
    if "{context}" in title and not default_context:
        raise TargetError(
            f"target {tid}: mr.default_context is needed because the title uses {{context}}"
        )
    if contexts and default_context and default_context not in contexts:
        raise TargetError(
            f"target {tid}: mr.default_context {default_context!r} is not in the contexts file"
        )
    label_types = raw.get("label_types") or {}
    if not isinstance(label_types, dict):
        raise TargetError(f"target {tid}: mr.label_types must map a label to a type")
    return MrFormat(
        title=title,
        body_prefix=body_prefix,
        default_type=default_type,
        default_context=default_context,
        label_types=tuple((str(k), str(v)) for k, v in label_types.items()),
        contexts=contexts,
    )


def _target(raw: dict, base_dir: Path | None = None) -> Target:
    tid = str(raw.get("id", ""))
    if not TARGET_ID.fullmatch(tid):
        raise TargetError(f"invalid target id {tid!r}")
    kind = str(raw.get("kind", "real"))
    if kind not in KINDS:
        raise TargetError(f"target {tid}: kind must be one of {', '.join(KINDS)}")
    project = str(raw.get("project") or "")
    if project and not PROJECT.fullmatch(project):
        raise TargetError(f"target {tid}: invalid project")
    mirror = str(raw.get("mirror") or "")
    if mirror and not MIRROR.fullmatch(mirror):
        raise TargetError(f"target {tid}: invalid mirror")
    pipeline = str(raw.get("pipeline") or "")
    if pipeline and not TARGET_ID.fullmatch(pipeline):
        raise TargetError(f"target {tid}: invalid pipeline")
    workdirs = tuple(check_workdir(w) or "." for w in raw.get("workdirs") or ())
    return Target(
        id=tid,
        name=str(raw.get("name") or tid),
        kind=kind,
        project=project,
        base=str(raw.get("base") or ""),
        mirror=mirror,
        workdirs=workdirs,
        context=tuple(str(c) for c in raw.get("context") or ()),
        read_repos=tuple(str(r) for r in raw.get("read_repos") or ()),
        write=bool(raw.get("write", True)),
        pipeline=pipeline,
        verify=tuple(str(c) for c in raw.get("verify") or ()),
        mr=_mr(tid, raw.get("mr"), base_dir),
    )


def parse(text: str, base_dir: Path | None = None) -> Registry:
    """The registry in `text`. `base_dir` is where a relative `mr.contexts_file` is read from."""
    data = YAML(typ="safe").load(text) or {}
    targets = tuple(_target(t, base_dir) for t in data.get("targets") or ())
    ids = [t.id for t in targets]
    if len(set(ids)) != len(ids):
        raise TargetError("duplicate target id")
    if not targets:
        raise TargetError("the registry has no targets")
    default = str(data.get("default") or targets[0].id)
    if default not in ids:
        raise TargetError(f"default target {default!r} is not defined")
    for t in targets:
        for r in t.read_repos:
            if r not in ids:
                raise TargetError(f"target {t.id}: read_repos names unknown target {r!r}")
    return Registry(targets, default)


def load(path: str | os.PathLike | None = None) -> Registry:
    """The registry from SFCT_TARGETS_FILE, or the file shipped beside this module."""
    file = Path(path or os.environ.get("SFCT_TARGETS_FILE") or DEFAULT_FILE)
    return parse(file.read_text(), file.parent)

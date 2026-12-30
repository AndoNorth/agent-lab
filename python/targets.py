"""The repos a run may work on, and the working directories inside them.

A run names a target by id and may name a working directory. Everything else about the repo (code host project,
mirror, base branch) comes from the registry file, never from the client, so a request cannot point a run at an
arbitrary repo. The wrapper resolves the target when a run starts, and the runner resolves it again to clone.
"""

from __future__ import annotations

import os
import re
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


def _target(raw: dict) -> Target:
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
    )


def parse(text: str) -> Registry:
    data = YAML(typ="safe").load(text) or {}
    targets = tuple(_target(t) for t in data.get("targets") or ())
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
    return parse(file.read_text())

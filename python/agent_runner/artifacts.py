"""The per-run artifact store: versioned files that pass a step's output to the next session and to the run page.

A run's artifacts live under `<root>/runs/<run id>/`. Every write creates an immutable version file
(`decisions.v2.json`) and records its sha256, size, writing step, job id and time in `manifest.json`, so a rerun adds a
version and never edits an old one. Each name has one writer, a session or the engine, and the store refuses the other.
"""

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from ruamel.yaml import YAML, YAMLError

from agent_runner.spec import Ratings, Spec

Writer = Literal["session", "engine"]

RUN_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
VISUAL = re.compile(r"visual-[a-z0-9][a-z0-9-]{0,39}\.html")
# A spec's figure is a pair: the session writes the draw.io source and only the engine writes the exported image.
FIGURE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
FIGURE_SOURCE = re.compile(r"figure-([a-z0-9][a-z0-9-]{0,39})\.drawio")
FIGURE_IMAGE = re.compile(r"figure-([a-z0-9][a-z0-9-]{0,39})\.drawio\.svg")

# Which writer owns each name. A visual is session written and shown on the run page in a sandboxed frame.
WRITERS: dict[str, Writer] = {
    "investigation.md": "session",
    "decisions.json": "session",
    "spec.md": "session",
    "spec.json": "engine",
    "answers.json": "engine",
    "feedback.json": "engine",
    "reopens.json": "engine",
    "run.json": "engine",
    "baseline.json": "engine",
    "workspace-events.json": "engine",
}

MAX_BYTES = 256 * 1024
MAX_VERSIONS = 20
MAX_NAMES = 40


class ArtifactError(Exception):
    """A refused write or read. `status` is the HTTP status the API answers with."""

    def __init__(self, status: int, reason: str, detail: list[str] | None = None) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.detail = detail or []


class FilesRefused(ArtifactError):
    """A session's files that failed a check, by file name, so a repair turn names only the files to rewrite."""

    def __init__(self, files: dict[str, list[str]]) -> None:
        super().__init__(
            422, "invalid_artifact", [f"{n}: {e}" for n, errs in files.items() for e in errs]
        )
        self.files = files


def writer_of(name: str) -> Writer | None:
    if name in WRITERS:
        return WRITERS[name]
    if VISUAL.fullmatch(name) or FIGURE_SOURCE.fullmatch(name):
        return "session"
    return "engine" if FIGURE_IMAGE.fullmatch(name) else None


def _stored(name: str, version: int) -> str:
    stem, dot, ext = name.rpartition(".")
    return f"{stem}.v{version}.{ext}"


# --- schemas -----------------------------------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Option(_Strict):
    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1)
    tradeoff: str = ""


class VisualRef(_Strict):
    artifact: str

    @model_validator(mode="after")
    def _is_a_visual_name(self) -> "VisualRef":
        if not VISUAL.fullmatch(self.artifact):
            raise ValueError(f"visual {self.artifact!r} must be named visual-<id>.html")
        return self


class Decision(_Strict):
    id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1)
    why: str = ""
    options: list[Option] = []
    recommended: str | None = None
    status: Literal["open", "held", "closed"] = "open"
    answer: str | None = None
    visual: VisualRef | None = None
    # The speccing contract's fields (docs/system-design/speccing-session.md). The engine writes them from spec.json.
    tier: Literal["ask", "agent", "fact"] | None = None
    ratings: Ratings | None = None
    score: int | None = None
    rank: int | None = None
    reason: str = ""
    citation: str | None = None
    # What the shaper reports and the engine's triage reads: a fact settled by a citation, and the must-ask marks.
    fact: bool = False
    reverses: bool = False
    touches: bool = False
    ticket_asks: bool = False
    approaches: bool = False
    reopens: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _recommended_is_an_option(self) -> "Decision":
        if self.fact:
            return self
        if len(self.options) < 2:
            raise ValueError(f"decision {self.id}: needs at least two options")
        if self.recommended not in {o.id for o in self.options}:
            raise ValueError(f"decision {self.id}: recommended is not one of its options")
        return self


class FigureRef(_Strict):
    """A figure the shaper draws: `figure-<id>.drawio` beside decisions.json. The engine exports its image."""

    id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1)

    @model_validator(mode="after")
    def _is_a_figure_id(self) -> "FigureRef":
        if not FIGURE_ID.fullmatch(self.id):
            raise ValueError(f"figure id {self.id!r} must be lowercase letters, digits and dashes")
        return self


class Decided(_Strict):
    title: str
    gist: str


class Decisions(_Strict):
    destination: str = Field(min_length=1)
    decisions: list[Decision]
    decided: list[Decided] = []
    fog: list[str] = []
    adr_candidates: list[str] = []
    figures: list[FigureRef] = []

    @model_validator(mode="after")
    def _ten_open_at_most(self) -> "Decisions":
        ids = [d.id for d in self.decisions]
        if len(ids) != len(set(ids)):
            raise ValueError("decision ids must be unique")
        fids = [f.id for f in self.figures]
        if len(fids) != len(set(fids)):
            raise ValueError("figure ids must be unique")
        # Rated decisions are cut by the engine, which holds the open ones to its cap; the shaper lists them all.
        rated = any(d.ratings for d in self.decisions)
        if not rated and sum(d.status == "open" for d in self.decisions) > 10:
            raise ValueError("at most ten decisions may be open in a round")
        if rated and sum(d.status == "open" for d in self.decisions if d.tier) > 10:
            raise ValueError("at most ten decisions may be open in a round")
        return self


class Answer(_Strict):
    decision_id: str = Field(min_length=1)
    option_id: str | None = None
    text: str | None = None
    kept_recommendation: bool = False
    # Who gave it: the agent's review in auto mode records its answers here as it records a person's.
    answered_by: Literal["person", "agent"] = "person"

    @model_validator(mode="after")
    def _chose_something(self) -> "Answer":
        if not self.option_id and not self.text:
            raise ValueError(f"answer {self.decision_id}: give an option id or text")
        return self


class FigureNote(_Strict):
    """What a person wrote on a selected figure: the shaper redraws it, so only words change a figure."""

    figure_id: str = Field(min_length=1)
    text: str = Field(min_length=1)


class Answers(_Strict):
    round: int = Field(ge=1)
    answers: list[Answer]
    figure_notes: list[FigureNote] = []


class Feedback(_Strict):
    gate: Literal["investigation", "spec"]
    text: str = ""
    size: Literal["small", "medium", "large"] | None = None


class Reopens(_Strict):
    """A person's request to ask decisions again. `after_answers` is the newest `answers.json` version when they asked,
    so an answer stored after it settles the decision again."""

    decisions: list[str] = Field(min_length=1)
    after_answers: int = Field(ge=0)


class BaselineCheck(_Strict):
    label: str
    command: str
    exit_code: int | None
    result: Literal["pass", "fail", "crash", "timeout"]
    duration_s: float
    output_tail: str


class Baseline(_Strict):
    """The verify commands run on the run's base commit. `incomplete` means a command never finished."""

    target: str
    base_sha: str
    commands_hash: str
    status: Literal["complete", "incomplete"]
    started_at: float
    finished_at: float
    red: int
    checks: list[BaselineCheck]
    reused: bool


class InvestigationHead(_Strict):
    tag: str = Field(min_length=1)
    size: Literal["small", "medium", "large"]
    base_sha: str = Field(min_length=7)
    candidates: list[str] = []


class Factory(_Strict):
    domains: list[str] = Field(min_length=1)
    profile: Literal["backend", "full-stack", "docs"]
    hot_reload: bool
    needs: list[str] = []
    sensitivity: str = "normal"
    validation: str = Field(min_length=1)


class SpecHead(BaseModel):
    model_config = ConfigDict(extra="allow")
    factory: Factory


def front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        raise ArtifactError(422, "invalid_artifact", ["front matter is missing"])
    end = text.find("\n---", 4)
    if end < 0:
        raise ArtifactError(422, "invalid_artifact", ["front matter is not closed"])
    try:
        head = YAML(typ="safe").load(text[4:end]) or {}
    except YAMLError as err:
        raise ArtifactError(
            422, "invalid_artifact", [f"front matter is not valid yaml: {err}"]
        ) from err
    if not isinstance(head, dict):
        raise ArtifactError(422, "invalid_artifact", ["front matter must be a mapping"])
    return head, text[end + 4 :].strip()


def _check(model: type[BaseModel], data: object) -> None:
    try:
        model.model_validate(data)
    except ValidationError as err:
        raise ArtifactError(
            422,
            "invalid_artifact",
            [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in err.errors()],
        ) from err


def _json(content: str) -> object:
    try:
        return json.loads(content)
    except ValueError as err:
        raise ArtifactError(422, "invalid_artifact", [f"not valid json: {err}"]) from err


def validate(name: str, content: str, *, base_sha: str | None = None) -> None:
    """Refuses content that does not match the name's schema. Raises ArtifactError(422).

    With `base_sha`, an investigation must name that commit, the one the run is pinned to."""
    if not content.strip():
        raise ArtifactError(422, "invalid_artifact", ["content is empty"])
    if name == "decisions.json":
        _check(Decisions, _json(content))
    elif name == "spec.json":
        _check(Spec, _json(content))
    elif name == "answers.json":
        _check(Answers, _json(content))
    elif name == "feedback.json":
        _check(Feedback, _json(content))
    elif name == "reopens.json":
        _check(Reopens, _json(content))
    elif name == "run.json":
        if not isinstance(_json(content), dict):
            raise ArtifactError(422, "invalid_artifact", ["run.json must be an object"])
    elif name == "baseline.json":
        _check(Baseline, _json(content))
    elif name == "investigation.md":
        head, body = front_matter(content)
        _check(InvestigationHead, head)
        if base_sha and head["base_sha"] != base_sha:
            raise ArtifactError(
                422, "invalid_artifact", [f"base_sha must be {base_sha}, not {head['base_sha']}"]
            )
        if not body:
            raise ArtifactError(422, "invalid_artifact", ["the findings are empty"])
    elif FIGURE_SOURCE.fullmatch(name):
        check_drawio(content)
    elif FIGURE_IMAGE.fullmatch(name):
        check_svg(content)
    elif name == "spec.md":
        head, body = front_matter(content)
        _check(SpecHead, head)
        if not body:
            raise ArtifactError(422, "invalid_artifact", ["the spec body is empty"])


def check_drawio(content: str) -> None:
    """A figure source is draw.io XML. Entities and doctypes are refused before the parser sees them, since the
    session writes the file and a parser expands entities by default."""
    if re.search(r"<!(DOCTYPE|ENTITY)", content, re.IGNORECASE):
        raise ArtifactError(422, "invalid_artifact", ["a doctype or entity is not allowed"])
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as err:
        raise ArtifactError(422, "invalid_artifact", [f"not valid xml: {err}"]) from err
    if root.tag not in ("mxfile", "mxGraphModel"):
        raise ArtifactError(
            422, "invalid_artifact", ["a draw.io file starts with <mxfile> or <mxGraphModel>"]
        )
    if not any(True for _ in root.iter("mxCell")):
        raise ArtifactError(422, "invalid_artifact", ["the diagram has no cells"])


def check_svg(content: str) -> None:
    """An exported image: an SVG with no script, which a viewer shows as a picture and never runs."""
    if "<svg" not in content[:2000]:
        raise ArtifactError(422, "invalid_artifact", ["not an svg"])
    if re.search(r"<script|\son[a-z]+\s*=", content, re.IGNORECASE):
        raise ArtifactError(422, "invalid_artifact", ["an svg may carry no script"])


def unfence(text: str) -> str:
    """The text without a code fence that a model put around it, or left open after it.

    A fence that opens and closes inside the text (a spec's own code block) is kept."""
    text = text.strip()
    lines = text.split("\n")
    fences = [i for i, line in enumerate(lines) if line.lstrip().startswith("```")]
    if len(fences) % 2 == 1:
        # An odd count means one fence belongs to a wrapper: the first line when it opens the text, else the last.
        drop = 0 if fences[0] == 0 else fences[-1]
        return "\n".join(lines[:drop] + lines[drop + 1 :]).strip()
    if len(fences) >= 2 and fences[0] == 0 and fences[-1] == len(lines) - 1:
        # A fence pair that wraps everything, unless the text is made of several separate blocks.
        inner = lines[1:-1]
        if not any(line.lstrip().startswith("```") for line in inner):
            return "\n".join(inner).strip()
    return text


def shape_errors(
    decisions: Decisions,
    answered_before: set[str],
    answered_last: set[str],
    engine_closed: set[str] = frozenset(),
) -> list[str]:
    """What a person's answers require of the next round: an answered decision is closed with its answer, and a
    session never closes a decision nobody answered. A fact, and a decision the engine closed in an earlier round
    (`engine_closed`), may stay closed."""
    errors = []
    for d in decisions.decisions:
        if d.id in answered_last and d.status != "closed":
            errors.append(f"decision {d.id} was answered and must be closed")
        if (
            d.status == "closed"
            and not d.fact
            and d.id not in answered_before | answered_last | engine_closed
        ):
            errors.append(f"decision {d.id} is closed but no person answered it")
    return errors


def _check_lineage(content: str, stored: int) -> None:
    """A spec version is the next one stored, so a rerun adds a version and never replaces one."""
    spec = json.loads(content)
    if spec["version"] != stored + 1:
        raise ArtifactError(409, "wrong_spec_version", [f"the next spec version is {stored + 1}"])


# --- store -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Version:
    name: str
    version: int
    sha256: str
    size: int
    writer: str
    step: str
    job_id: str
    at: float

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class ArtifactStore:
    def __init__(self, root: Path) -> None:
        self._root = root / "runs"
        self._lock = threading.Lock()

    def _dir(self, run_id: str) -> Path:
        if not RUN_ID.fullmatch(run_id):
            raise ArtifactError(400, "invalid_run_id")
        return self._root / run_id

    def _manifest(self, run_dir: Path) -> dict[str, list[dict]]:
        try:
            return json.loads((run_dir / "manifest.json").read_text())
        except FileNotFoundError:
            return {}

    def put(
        self,
        run_id: str,
        name: str,
        content: str,
        *,
        writer: Writer,
        step: str,
        job_id: str = "",
        redact: tuple[str, ...] = (),
    ) -> Version:
        owner = writer_of(name)
        if owner is None:
            raise ArtifactError(400, "unknown_artifact")
        if owner != writer:
            raise ArtifactError(403, "wrong_writer", [f"{name} is written by the {owner}"])
        for secret in redact:
            if len(secret) >= 8:
                content = content.replace(secret, "[redacted]")
        data = content.encode()
        if len(data) > MAX_BYTES:
            raise ArtifactError(413, "artifact_too_large")
        validate(name, content)
        run_dir = self._dir(run_id)
        with self._lock:
            run_dir.mkdir(parents=True, exist_ok=True)
            manifest = self._manifest(run_dir)
            versions = manifest.setdefault(name, [])
            if name == "spec.json":
                _check_lineage(content, len(versions))
            if len(versions) >= MAX_VERSIONS:
                raise ArtifactError(409, "too_many_versions")
            if len(manifest) > MAX_NAMES:
                raise ArtifactError(409, "too_many_artifacts")
            record = Version(
                name,
                len(versions) + 1,
                hashlib.sha256(data).hexdigest(),
                len(data),
                writer,
                step,
                job_id,
                time.time(),
            )
            try:
                with open(run_dir / _stored(name, record.version), "xb") as f:
                    f.write(data)
            except FileExistsError as err:
                raise ArtifactError(409, "version_exists") from err
            versions.append(record.as_dict())
            tmp = run_dir / "manifest.json.tmp"
            tmp.write_text(json.dumps(manifest, indent=1))
            os.replace(tmp, run_dir / "manifest.json")
        return record

    def runs(self) -> list[str]:
        """The ids of the runs that have stored anything, for a reader that rebuilds an index of them."""
        if not self._root.is_dir():
            return []
        return sorted(d.name for d in self._root.iterdir() if (d / "manifest.json").is_file())

    def listing(self, run_id: str) -> list[dict]:
        manifest = self._manifest(self._dir(run_id))
        return [
            {"name": name, "current": versions[-1]["version"], "versions": versions}
            for name, versions in sorted(manifest.items())
            if versions
        ]

    def get(self, run_id: str, name: str, version: int | None = None) -> tuple[Version, str]:
        run_dir = self._dir(run_id)
        versions = self._manifest(run_dir).get(name)
        if not versions:
            raise ArtifactError(404, "not_found")
        chosen = (
            versions[-1]
            if version is None
            else next((v for v in versions if v["version"] == version), None)
        )
        if chosen is None:
            raise ArtifactError(404, "not_found")
        record = Version(**chosen)
        return record, (run_dir / _stored(name, record.version)).read_text()

    def stale_runs(self, older_than_days: float, now: float | None = None) -> list[str]:
        """Runs whose newest artifact is older than the limit. Advisory only: nothing here deletes anything."""
        cutoff = (now or time.time()) - older_than_days * 86400
        stale = []
        if self._root.is_dir():
            for run_dir in sorted(self._root.iterdir()):
                newest = max(
                    (v["at"] for vs in self._manifest(run_dir).values() for v in vs), default=None
                )
                if newest is not None and newest < cutoff:
                    stale.append(run_dir.name)
        return stale

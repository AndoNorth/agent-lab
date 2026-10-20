"""What part of JIRA the agent looks at, and how a JIRA status reads in the neutral vocabulary.

The scope is one read-only file, so a team, a sprint or a status can be changed without code. It only changes the JQL
that is sent to the two allowed read commands: nothing in it can start a write.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ruamel.yaml import YAML

NEUTRAL = ("ready", "running", "needs-input", "in-review", "done", "failed")
NAME = re.compile(r"[A-Za-z0-9._-]{1,40}")
LABEL = re.compile(r"[A-Za-z0-9._:-]{1,64}")
FIELD_ID = re.compile(r"customfield_[0-9]{1,8}")


@dataclass(frozen=True)
class Scope:
    base_jql: str
    labels: tuple[str, ...] = ("aiatm-sandbox",)
    # The JIRA statuses a ticket may be dispatched from. Done, Rejected and every other status never list as ready.
    dispatch_statuses: tuple[str, ...] = ("To Do",)
    site_url: str | None = None
    acceptance_field: str | None = None
    team_field: str | None = None
    # JIRA status name -> neutral status. A status that is not listed reads as no status.
    status_map: dict[str, str] = field(default_factory=dict)
    # Name -> a JQL fragment, for example one per team. All groups are in play unless `group` picks one.
    groups: dict[str, str] = field(default_factory=dict)
    sprints: dict[str, str] = field(default_factory=dict)
    group: str | None = None
    sprint: str | None = None
    # How many tickets a listing may hold, when that is more than the caller asks for. A board holds more than a default page.
    list_limit: int = 0
    cache_ttl_s: float = 0.0
    cache_file: Path | None = None
    replay: bool = False
    # Waives the opt-in label so a board can be shown without labelled tickets. For a demonstration only: never live.
    demo_no_label: bool = False

    def validate(self) -> "Scope":
        if not self.base_jql.strip():
            raise ValueError(
                "AIATM_JIRA_BASE_JQL is required: it scopes every read to a team or project"
            )
        bad = [x for x in self.labels if not LABEL.fullmatch(x)]
        if bad:
            raise ValueError(f"opt-in label {bad[0]!r} is not a plain label")
        if not self.labels and not self.demo_no_label:
            # Without the label every ticket of the scope would be in play, so only the loud demo setting may waive it.
            raise ValueError("an opt-in label is required: it is what puts a ticket in play")
        if self.demo_no_label and os.environ.get("AIATM_PROFILE") == "live":
            raise ValueError(
                "AIATM_JIRA_DEMO_NO_LABEL is refused in the live profile: real runs always filter by label"
            )
        if not self.dispatch_statuses or any(not x.strip() for x in self.dispatch_statuses):
            raise ValueError("dispatch_statuses must name at least one JIRA status")
        for fid in (self.acceptance_field, self.team_field):
            if fid and not FIELD_ID.fullmatch(fid):
                raise ValueError(
                    f"field {fid!r} is not a custom field id such as customfield_10001"
                )
        for jira_status, neutral in self.status_map.items():
            if neutral not in NEUTRAL:
                raise ValueError(
                    f"status_map maps {jira_status!r} to {neutral!r}, which is not one of {NEUTRAL}"
                )
        for kind, chosen, known in (
            ("group", self.group, self.groups),
            ("sprint", self.sprint, self.sprints),
        ):
            if chosen is not None and chosen not in known:
                raise ValueError(f"{kind} {chosen!r} is not defined: {sorted(known)}")
        if not 0 <= self.list_limit <= 500:
            raise ValueError("list_limit is between 1 and 500, or 0 for the caller's limit")
        for name in (*self.groups, *self.sprints):
            if not NAME.fullmatch(name):
                raise ValueError(f"name {name!r} is not a plain name")
        return self


def load(env: dict[str, str] | None = None) -> Scope:
    """The scope from the file named by AIATM_JIRA_CONFIG_FILE, if any, over the plain AIATM_JIRA_* settings."""
    env = dict(os.environ if env is None else env)
    data: dict = {}
    path = env.get("AIATM_JIRA_CONFIG_FILE")
    if path:
        loaded = YAML(typ="safe").load(Path(path).read_text())
        if not isinstance(loaded, dict):
            raise ValueError(f"{path} is not a mapping")
        data = loaded

    def pick(name: str, key: str, default=None):
        return env.get(name) or data.get(key) or default

    labels = data.get("opt_in_labels")
    if env.get("AIATM_JIRA_SANDBOX_LABEL"):
        # One label, or several separated by commas: a ticket with any of them is in play.
        labels = [x.strip() for x in env["AIATM_JIRA_SANDBOX_LABEL"].split(",") if x.strip()]
    cache_file = pick("AIATM_JIRA_CACHE_FILE", "cache_file")
    fields = data.get("fields") or {}
    return Scope(
        base_jql=str(pick("AIATM_JIRA_BASE_JQL", "base_jql", "")),
        labels=tuple(str(x) for x in (labels if labels is not None else ["aiatm-sandbox"])),
        dispatch_statuses=tuple(str(x) for x in (data.get("dispatch_statuses") or ["To Do"])),
        site_url=pick("AIATM_JIRA_SITE_URL", "site_url"),
        acceptance_field=env.get("AIATM_JIRA_ACCEPTANCE_FIELD") or fields.get("acceptance"),
        team_field=fields.get("team"),
        status_map={str(k): str(v) for k, v in (data.get("status_map") or {}).items()},
        groups={str(k): str(v) for k, v in (data.get("groups") or {}).items()},
        sprints={str(k): str(v) for k, v in (data.get("sprints") or {}).items()},
        group=env.get("AIATM_JIRA_GROUP") or None,
        sprint=env.get("AIATM_JIRA_SPRINT") or data.get("default_sprint") or None,
        list_limit=int(env.get("AIATM_JIRA_LIST_LIMIT") or data.get("list_limit") or 0),
        cache_ttl_s=float(env.get("AIATM_JIRA_CACHE_TTL_S") or data.get("cache_ttl_s") or 0),
        cache_file=Path(cache_file) if cache_file else None,
        replay=(env.get("AIATM_JIRA_SOURCE") or data.get("source") or "acli") == "cache",
        demo_no_label=(env.get("AIATM_JIRA_DEMO_NO_LABEL") or str(data.get("demo_no_label", "")))
        .strip()
        .lower()
        in ("1", "true", "yes"),
    ).validate()

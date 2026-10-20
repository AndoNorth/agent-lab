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
    cache_ttl_s: float = 0.0
    cache_file: Path | None = None
    replay: bool = False

    def validate(self) -> "Scope":
        if not self.base_jql.strip():
            raise ValueError(
                "AIATM_JIRA_BASE_JQL is required: it scopes every read to a team or project"
            )
        bad = [x for x in self.labels if not LABEL.fullmatch(x)]
        if bad:
            raise ValueError(f"opt-in label {bad[0]!r} is not a plain label")
        if not self.labels and not self.replay:
            # Without the label every ticket of the scope would be in play, so only a replay of a snapshot may waive it.
            raise ValueError("an opt-in label is required: it is what puts a ticket in play")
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
        labels = [env["AIATM_JIRA_SANDBOX_LABEL"]]
    cache_file = pick("AIATM_JIRA_CACHE_FILE", "cache_file")
    fields = data.get("fields") or {}
    return Scope(
        base_jql=str(pick("AIATM_JIRA_BASE_JQL", "base_jql", "")),
        labels=tuple(str(x) for x in (labels if labels is not None else ["aiatm-sandbox"])),
        site_url=pick("AIATM_JIRA_SITE_URL", "site_url"),
        acceptance_field=env.get("AIATM_JIRA_ACCEPTANCE_FIELD") or fields.get("acceptance"),
        team_field=fields.get("team"),
        status_map={str(k): str(v) for k, v in (data.get("status_map") or {}).items()},
        groups={str(k): str(v) for k, v in (data.get("groups") or {}).items()},
        sprints={str(k): str(v) for k, v in (data.get("sprints") or {}).items()},
        group=env.get("AIATM_JIRA_GROUP") or None,
        sprint=env.get("AIATM_JIRA_SPRINT") or data.get("default_sprint") or None,
        cache_ttl_s=float(env.get("AIATM_JIRA_CACHE_TTL_S") or data.get("cache_ttl_s") or 0),
        cache_file=Path(cache_file) if cache_file else None,
        replay=(env.get("AIATM_JIRA_SOURCE") or data.get("source") or "acli") == "cache",
    ).validate()

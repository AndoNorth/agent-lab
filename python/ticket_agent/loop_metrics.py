"""Loops and tool use per project workspace, read from the metrics database.

A project is the project layer a run's AI workspace was built from, and a build is that layer at a factory commit.
The loop kinds, tool metrics and the rules for comparing builds are in docs/system-design/metrics.md, "Loops and tools
per project workspace".
"""

import json
import re
import statistics
from collections import Counter, defaultdict
from datetime import timedelta

from ticket_agent.loop_kinds import CEILINGS, GATE_OF, KINDS, POINTS_TO
from ticket_agent.metrics import (
    ENDED,
    InvalidQuery,
    MetricsStore,
    _order,
    _ts,
    metric,
    window_s,
)

# The reference kit's minimum: a side with fewer ended runs answers `too_few` and no difference.
MIN_SIDE = 8
LOOPS_BY = ("kind", "step", "pipeline", "build", "target")
TOOLS_BY = ("tool", "build")
PROJECT = re.compile(r"[a-z0-9][a-z0-9-]*")
LATEST = 10
# The guard report's thresholds: a rule over this many refusals in this many days, or this many in one run.
FLAG_DAYS = 14
FLAG_TOTAL = 10
FLAG_IN_RUN = 3
UNUSED_DAYS = 30
POINTS_TO_REFUSAL = {
    "allow": "An allow entry in the layer's settings.add.json when the project needs the command, otherwise a note in the step's agent file",
    "guard": "The step's agent file or the repo card's Never section when the rule is right; the layer's .claude/hooks/local-patterns.txt when it is wrong",
}


class UnknownProject(LookupError):
    """A project no run has used, answered as a 404 that lists the known ones."""

    def __init__(self, known: list[str]) -> None:
        super().__init__("unknown_project")
        self.known = known


def known_projects(store: MetricsStore) -> list[str]:
    return [r[0] for r in store.rows("SELECT DISTINCT project FROM runs ORDER BY project")]


def check_project(store: MetricsStore, project: str | None) -> None:
    if project is None:
        return
    if not PROJECT.fullmatch(project):
        raise InvalidQuery(
            "invalid_project", ["a layer name: lowercase letters, digits and hyphens, or none"]
        )
    known = known_projects(store)
    if project not in known:
        raise UnknownProject(known)


def _load(
    store: MetricsStore, window: str, project: str | None, now: float | None, ended: bool = True
) -> list[dict]:
    """The window's runs, each with its step rows in order and its `tool_use` counts, ended runs only by default."""
    since = (now if now is not None else store.now()) - window_s(window)
    sql = "SELECT * FROM runs WHERE recorded_ts >= ?"
    params: list = [since]
    if project is not None:
        sql += " AND project = ?"
        params.append(project)
    runs = {
        r["run_id"]: {**dict(r), "rows": [], "tool": defaultdict(Counter)}
        for r in store.rows(sql + " ORDER BY recorded_ts", tuple(params))
        if not ended or r["outcome"] in ENDED
    }
    for s in store.rows(
        "SELECT s.* FROM steps s JOIN runs r USING (run_id) WHERE r.recorded_ts >= ? ORDER BY s.run_id, s.seq",
        (since,),
    ):
        if s["run_id"] in runs:
            runs[s["run_id"]]["rows"].append(dict(s))
    for t in store.rows(
        "SELECT t.* FROM tool_use t JOIN runs r USING (run_id) WHERE r.recorded_ts >= ?", (since,)
    ):
        if t["run_id"] in runs:
            runs[t["run_id"]]["tool"][t["kind"]][t["key"]] += t["count"]
    return list(runs.values())


def _end_ts(row: dict) -> float | None:
    start = _ts(row["started_at"])
    return (
        None if start is None or row["duration_ms"] is None else start + row["duration_ms"] / 1000
    )


def _added_ms(rows: list[dict], i: int) -> int | None:
    """What a loop row adds: its own time plus the wait before it. The wait is the gate's or the CI watch's row, which
    holds a person's time or the CI time, and for a stop or a restart the gap from the failed row's end to this start."""
    row, prev = rows[i], rows[i - 1] if i else None
    own = row["duration_ms"] or 0
    if prev is None:
        return own
    if row["loop_kind"] in ("budget_stop", "restart"):
        end, start = _end_ts(prev), _ts(row["started_at"])
        return own + (
            max(0, round((start - end) * 1000)) if end is not None and start is not None else 0
        )
    return own + (prev["duration_ms"] or 0)


def _causes(kind: str, hits: list[tuple[dict, dict]]) -> dict:
    """Fixed names (check names, error kinds) are counted. Free text is listed, newest first, and never grouped."""
    names = Counter()
    for row, _ in hits:
        names.update(json.loads(row["cause"]) if row["cause"] else [])
    latest = [
        {
            "run_id": row["run_id"],
            "step": row["step"],
            "text": row["feedback"],
            "answers": json.loads(row["answers"]) if row["answers"] else None,
        }
        for row, _ in sorted(hits, key=lambda h: h[1]["recorded_ts"], reverse=True)[:LATEST]
        if row["feedback"] or row["answers"]
    ]
    return {
        "counted": [
            {"name": n, "count": c}
            for n, c in sorted(names.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "latest": latest,
    }


def _kinds(runs: list[dict], keep=lambda row: True) -> list[dict]:
    """Loops by kind over `runs`, which are the ended runs of one side. `keep` narrows the counted rows."""
    n = len(runs)
    partial = any(not r["steps_complete"] for r in runs)
    answer = []
    for kind in KINDS:
        hits: list[tuple[dict, dict]] = []
        added_ms = 0
        added_cost = 0.0
        with_loop = 0
        ceiling_runs = 0
        for run in runs:
            rows = run["rows"]
            mine = [i for i, row in enumerate(rows) if row["loop_kind"] == kind and keep(row)]
            if kind == "retry":
                extra = sum(max(0, row["attempts"] - 1) for row in rows if keep(row))
                hits += [(row, run) for row in rows if keep(row) and row["attempts"] > 1]
                if extra:
                    with_loop += 1
                continue
            if not mine:
                continue
            with_loop += 1
            hits += [(rows[i], run) for i in mine]
            added_ms += sum(_added_ms(rows, i) or 0 for i in mine)
            added_cost += sum(rows[i]["cost_usd"] or 0.0 for i in mine)
            if _hit_ceiling(kind, rows, mine):
                ceiling_runs += 1
        if kind == "retry":
            total = sum(
                max(0, row["attempts"] - 1) for run in runs for row in run["rows"] if keep(row)
            )
        else:
            total = len(hits)
        answer.append(
            {
                "kind": kind,
                "loops": metric(
                    total, "count", "down", "step_rows", partial=partial or kind == "retry"
                ),
                "loops_per_run": metric(
                    round(total / n, 4) if n else None,
                    "count",
                    "down",
                    "step_rows",
                    partial=partial or kind == "retry",
                ),
                "share_of_runs": metric(
                    round(with_loop / n, 4) if n else None,
                    "share",
                    "down",
                    "step_rows",
                    partial=partial or kind == "retry",
                ),
                "time_added_ms": metric(added_ms, "ms", "down", "step_rows", partial=partial),
                "cost_added_usd": metric(
                    round(added_cost, 6), "usd", "down", "step_rows", partial=partial
                ),
                "ceiling_hits": metric(ceiling_runs, "count", "down", "step_rows", partial=partial),
                "causes": _causes(kind, hits),
                "points_to": POINTS_TO[kind],
                # A retry that succeeded leaves no row, so a retry count waits for the per-attempt rows.
                **(
                    {"note": "counts only attempts of rows that failed every attempt"}
                    if kind == "retry"
                    else {}
                ),
            }
        )
    return answer


def _hit_ceiling(kind: str, rows: list[dict], mine: list[int]) -> bool:
    """Whether a run's loops of a kind reached the workflow's ceiling for it."""
    if kind == "ci_fix":
        return any(
            r["step"] == "watch_ci" and "fix attempts" in (r["last_error"] or "") for r in rows
        )
    ceiling = CEILINGS.get(kind)
    if ceiling is None:
        return False
    if kind == "question_round":
        phases = Counter(rows[i]["step"] for i in mine)
        return any(n >= ceiling for n in phases.values())
    return len(mine) >= ceiling


def _send_back_rates(runs: list[dict]) -> list[dict]:
    answer = []
    for kind, gate in GATE_OF.items():
        rows = sent = 0
        for run in runs:
            seq = run["rows"]
            for i, row in enumerate(seq):
                if row["step"] == gate:
                    rows += 1
                    if i + 1 < len(seq) and seq[i + 1]["loop_kind"] == kind:
                        sent += 1
        if rows:
            answer.append(
                {
                    "gate": gate,
                    "rows": rows,
                    "send_back_rate": metric(round(sent / rows, 4), "share", "down", "step_rows"),
                }
            )
    return sorted(answer, key=lambda g: _order(g["gate"]))


def _lead_time(runs: list[dict]) -> dict:
    """Per step, visits per ticket times the mean hours a visit took, which adds up to the time a ticket's rows took."""
    tickets = {r["ticket_key"] or r["run_id"] for r in runs}
    durations: dict[str, list[int]] = defaultdict(list)
    visits: Counter = Counter()
    for run in runs:
        for row in run["rows"]:
            visits[row["step"]] += 1
            if row["duration_ms"] is not None:
                durations[row["step"]].append(row["duration_ms"])
    steps = []
    for step in sorted(visits, key=_order):
        found = durations.get(step)
        if not found:
            continue
        per_ticket = visits[step] / len(tickets)
        mean_ms = statistics.fmean(found)
        steps.append(
            {
                "step": step,
                "visits_per_ticket": metric(round(per_ticket, 4), "count", "neither", "step_rows"),
                "mean_ms_per_visit": metric(round(mean_ms), "ms", "down", "step_rows"),
                "ms_per_ticket": metric(round(per_ticket * mean_ms), "ms", "down", "step_rows"),
            }
        )
    largest = max(steps, key=lambda s: s["ms_per_ticket"]["value"], default=None)
    return {"steps": steps, "largest": largest["step"] if largest else None}


def _completed(runs: list[dict]) -> dict:
    """Medians over COMPLETED runs only, so failed runs do not pull them down."""
    done = [r for r in runs if r["outcome"] == "COMPLETED"]
    spans = []
    for run in done:
        ends = [e for e in map(_end_ts, run["rows"]) if e is not None]
        start = _ts(run["started_at"])
        if ends and start is not None:
            spans.append(round((max(ends) - start) * 1000))
    return {
        "completed_runs": len(done),
        "run_ms": metric(
            round(statistics.median(spans)) if spans else None, "ms", "down", "step_rows"
        ),
        "run_tokens": metric(
            int(statistics.median(r["tokens"] for r in done)) if done else None,
            "tokens",
            "down",
            "run_json",
        ),
    }


def _builds(runs: list[dict]) -> list[dict]:
    by: dict[str, int] = Counter(r["workspace_build"] or "none" for r in runs)
    return [
        {"build": b, "ended_runs": n, "too_few": n < MIN_SIDE}
        for b, n in sorted(by.items(), key=lambda kv: kv[0])
    ]


def _group(runs: list[dict], by: str) -> list[tuple[str, list[dict], object]]:
    """The sides `by` splits the runs into, each with its runs and the row filter that narrows its loops."""
    if by == "step":
        steps = sorted({row["step"] for r in runs for row in r["rows"]}, key=_order)
        return [
            (
                s,
                [r for r in runs if any(x["step"] == s for x in r["rows"])],
                lambda row, s=s: row["step"] == s,
            )
            for s in steps
        ]
    key = {"pipeline": "pipeline", "build": "workspace_build", "target": "target"}[by]
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in runs:
        groups[str(r[key] or "none")].append(r)
    return [(k, v, lambda row: True) for k, v in sorted(groups.items())]


def loops(
    store: MetricsStore,
    window: str,
    project: str | None,
    by: str = "kind",
    now: float | None = None,
) -> dict:
    if by not in LOOPS_BY:
        raise InvalidQuery("invalid_by", LOOPS_BY)
    check_project(store, project)
    runs = _load(store, window, project, now)
    partial = any(r["project"] == "none" for r in runs) or any(
        not r["steps_complete"] for r in runs
    )
    answer = {
        "window": window,
        "project": project,
        "by": by,
        "ended_runs": metric(len(runs), "count", "neither", "run_json", partial=partial),
        "builds": _builds(runs),
        "kinds": _kinds(runs),
        "send_back_rate_per_gate": _send_back_rates(runs),
        "lead_time_per_ticket": _lead_time(runs),
        **_completed(runs),
        # Tokens spent on attempts that failed before the attempt that returned wait for the per-attempt rows.
        "tokens_on_retried_attempts": metric(None, "tokens", "down", "run_json", partial=True),
    }
    if by != "kind":
        groups = []
        for key, side, keep in _group(runs, by):
            group = {"key": key, "ended_runs": len(side), "kinds": _kinds(side, keep)}
            if by == "build":
                group["too_few"] = len(side) < MIN_SIDE
            groups.append(group)
        answer["groups"] = groups
        if by == "build":
            answer["comparison"] = _comparison(groups)
    return answer


def _comparison(groups: list[dict]) -> dict:
    """The two builds with the newest runs side by side as numbers, never a verdict, and none when a side is too small."""
    real = [g for g in groups if g["key"] != "none"]
    if len(real) < 2:
        return {
            "too_few": False,
            "difference": None,
            "reason": "fewer than two builds in the window",
        }
    previous, newest = real[-2], real[-1]
    too_few = previous["too_few"] or newest["too_few"]
    difference = None
    if not too_few:
        difference = {
            n["kind"]: metric(
                round((n["loops_per_run"]["value"] or 0) - (p["loops_per_run"]["value"] or 0), 4),
                "count",
                "down",
                "step_rows",
            )
            for p, n in zip(previous["kinds"], newest["kinds"], strict=True)
        }
    return {
        "previous": previous["key"],
        "newest": newest["key"],
        "too_few": too_few,
        "difference": difference,
    }


# -- tools -----------------------------------------------------------------------------------------


def _sum(runs: list[dict], kind: str) -> Counter:
    total: Counter = Counter()
    for run in runs:
        total.update(run["tool"].get(kind, {}))
    return total


def _flags(store: MetricsStore, project: str | None, now: float | None) -> dict[str, dict]:
    """Each refusal rule's count over the last 14 days and its most in one run, whatever window the endpoint answers."""
    since = (now if now is not None else store.now()) - timedelta(days=FLAG_DAYS).total_seconds()
    sql = (
        "SELECT t.key, t.run_id, SUM(t.count) AS n FROM tool_use t JOIN runs r USING (run_id)"
        " WHERE t.kind = 'refused' AND r.recorded_ts >= ?"
    )
    params: list = [since]
    if project is not None:
        sql += " AND r.project = ?"
        params.append(project)
    found: dict[str, dict] = {}
    for r in store.rows(sql + " GROUP BY t.key, t.run_id", tuple(params)):
        f = found.setdefault(r["key"], {"total": 0, "in_one_run": 0})
        f["total"] += r["n"]
        f["in_one_run"] = max(f["in_one_run"], r["n"])
    return found


def _refusals(runs: list[dict], flags: dict[str, dict], partial: bool) -> list[dict]:
    counts = _sum(runs, "refused")
    answer = []
    for rule in sorted(counts, key=lambda k: (-counts[k], k)):
        f = flags.get(rule, {"total": 0, "in_one_run": 0})
        reason = (
            f"more than {FLAG_TOTAL} in {FLAG_DAYS} days"
            if f["total"] > FLAG_TOTAL
            else f"{FLAG_IN_RUN} or more in one run"
            if f["in_one_run"] >= FLAG_IN_RUN
            else None
        )
        answer.append(
            {
                "rule": rule,
                "count": metric(counts[rule], "count", "down", "tool_use", partial=partial),
                "runs": metric(
                    sum(1 for r in runs if r["tool"].get("refused", {}).get(rule)),
                    "count",
                    "down",
                    "tool_use",
                ),
                "refused_in_14_days": metric(f["total"], "count", "down", "tool_use"),
                "most_in_one_run": metric(f["in_one_run"], "count", "down", "tool_use"),
                # A flag is a question for a person, never proof that the rule is wrong.
                "flag": {"flagged": reason is not None, "reason": reason},
                "points_to": POINTS_TO_REFUSAL.get(rule.split(":", 1)[0]),
            }
        )
    return answer


def _agents(runs: list[dict]) -> list[dict]:
    found: dict[str, dict] = {}
    for run in runs:
        for row in run["rows"]:
            if not row["agent"]:
                continue
            a = found.setdefault(row["agent"], {"steps": 0, "loops": 0, "failures": 0, "cost": 0.0})
            a["steps"] += 1
            a["loops"] += bool(row["loop_kind"])
            a["failures"] += row["status"] == "failed"
            a["cost"] += row["cost_usd"] or 0.0
    return [
        {
            "agent": name,
            "steps": metric(a["steps"], "count", "neither", "step_rows"),
            "loops": metric(a["loops"], "count", "down", "step_rows"),
            "failures": metric(a["failures"], "count", "down", "step_rows"),
            "cost_usd": metric(round(a["cost"], 6), "usd", "down", "step_rows"),
        }
        for name, a in sorted(found.items())
    ]


def _inventory(store: MetricsStore, project: str | None, now: float | None) -> list[dict]:
    """Each tool the project's newest build holds beside its use in the last 30 days."""
    sql = "SELECT * FROM workspace_builds"
    params: tuple = ()
    if project is not None:
        sql += " WHERE layer = ?"
        params = (project,)
    newest: dict[str, dict] = {}
    for b in store.rows(sql + " ORDER BY last_seen_ts", params):
        newest[b["layer"]] = dict(b)
    answer = []
    for layer, b in sorted(newest.items()):
        inventory = json.loads(b["inventory"] or "null") or {}
        used = _load(store, f"{UNUSED_DAYS}d", layer, now)
        agents = {a["agent"] for a in _agents(used)}
        skills = _sum(used, "skills")
        scripts = " ".join(_sum(used, "scripts"))
        tools = [("agent", n, n in agents) for n in inventory.get("agents") or []]
        tools += [("skill", n, n in skills) for n in inventory.get("skills") or []]
        tools += [("script", n, n in scripts) for n in inventory.get("scripts") or []]
        tools += [("hook_script", n, None) for n in inventory.get("hook_scripts") or []]
        verify = _sum(used, "scripts")
        tools += [("verify", n, any(n in k for k in verify)) for n in inventory.get("verify") or []]
        answer.append(
            {
                "project": layer,
                "build": b["build"],
                "guard_patterns": metric(
                    inventory.get("guard_patterns"), "count", "neither", "workspace_build"
                ),
                "pipelines": inventory.get("pipelines") or [],
                "tools": [
                    {"kind": k, "name": n, "used": u, "unused": u is False} for k, n, u in tools
                ],
                "use_window": f"{UNUSED_DAYS}d",
            }
        )
    return answer


def _tool_sections(runs: list[dict], flags: dict[str, dict], partial: bool) -> dict:
    calls, errors = _sum(runs, "calls"), _sum(runs, "errors")
    return {
        "calls_by_tool": [
            {
                "tool": t,
                "calls": metric(calls[t], "count", "neither", "tool_use", partial=partial),
                "errors": metric(errors[t], "count", "down", "tool_use", partial=partial),
            }
            for t in sorted(calls, key=lambda k: (-calls[k], k))
        ],
        "refusals": _refusals(runs, flags, partial),
        "named_agent_use": _agents(runs),
        # Zero while sessions have no Skill or subagent tool, which is a fact the numbers cannot tell from disuse.
        "skill_calls": [
            {"skill": k, "calls": metric(n, "count", "neither", "tool_use")}
            for k, n in sorted(_sum(runs, "skills").items())
        ],
        "subagent_calls": [
            {"agent": k, "calls": metric(n, "count", "neither", "tool_use")}
            for k, n in sorted(_sum(runs, "agents").items())
        ],
        "script_runs": [
            {"script": k, "calls": metric(n, "count", "neither", "tool_use")}
            for k, n in sorted(_sum(runs, "scripts").items())
        ],
    }


def tools(
    store: MetricsStore,
    window: str,
    project: str | None,
    by: str = "tool",
    now: float | None = None,
) -> dict:
    if by not in TOOLS_BY:
        raise InvalidQuery("invalid_by", TOOLS_BY)
    check_project(store, project)
    runs = _load(store, window, project, now)
    recorded = [r for r in runs if r["tool"]]
    partial = len(recorded) < len(runs) or any(r["project"] == "none" for r in runs)
    flags = _flags(store, project, now)
    answer = {
        "window": window,
        "project": project,
        "by": by,
        "ended_runs": metric(len(runs), "count", "neither", "run_json", partial=partial),
        "builds": _builds(runs),
        **_tool_sections(runs, flags, partial),
        "inventory_against_use": _inventory(store, project, now),
    }
    if by == "build":
        groups = []
        for key, side, _ in _group(runs, "build"):
            side_partial = any(not r["tool"] for r in side)
            groups.append(
                {
                    "key": key,
                    "ended_runs": len(side),
                    "too_few": len(side) < MIN_SIDE,
                    **_tool_sections(side, flags, side_partial),
                }
            )
        answer["groups"] = groups
    return answer


# -- projects --------------------------------------------------------------------------------------


def projects(store: MetricsStore, window: str, now: float | None = None) -> dict:
    """Each project with its runs, first-pass success, loops per run, lead time, cost per completed run, refusals and newest build."""
    everyone = _load(store, window, None, now)
    answer = []
    for project in sorted({r["project"] for r in everyone}):
        runs = [r for r in everyone if r["project"] == project]
        n = len(runs)
        partial = project == "none" or any(not r["steps_complete"] for r in runs)
        first_pass = [
            r
            for r in runs
            if r["outcome"] == "COMPLETED" and not r["send_backs"] and not r["retried"]
        ]
        loop_rows = sum(1 for r in runs for row in r["rows"] if row["loop_kind"])
        done = [r for r in runs if r["outcome"] == "COMPLETED"]
        lead = _lead_time(runs)
        build = store.rows(
            "SELECT build FROM workspace_builds WHERE layer = ? ORDER BY last_seen_ts DESC LIMIT 1",
            (project,),
        )
        cost = sum(r["cost_usd"] for r in done)
        answer.append(
            {
                "project": project,
                "ended_runs": metric(n, "count", "neither", "run_json", partial=partial),
                "first_pass_success": metric(
                    round(len(first_pass) / n, 4), "share", "up", "run_json", partial=True
                ),
                "loops_per_run": metric(
                    round(loop_rows / n, 4), "count", "down", "step_rows", partial=partial
                ),
                "lead_time_ms_per_ticket": metric(
                    sum(s["ms_per_ticket"]["value"] for s in lead["steps"]),
                    "ms",
                    "down",
                    "step_rows",
                    partial=partial,
                ),
                "cost_per_completed_run": metric(
                    round(cost / len(done), 6) if done else None,
                    "usd",
                    "down",
                    "run_json",
                    partial=partial,
                ),
                "refusals": metric(
                    sum(_sum(runs, "refused").values()),
                    "count",
                    "down",
                    "tool_use",
                    partial=any(not r["tool"] for r in runs),
                ),
                "newest_build": build[0]["build"] if build else None,
            }
        )
    return {"window": window, "projects": answer}


# -- report ----------------------------------------------------------------------------------------


def _hours(ms: int) -> str:
    return f"{ms / 3_600_000:.1f} h"


def _said(latest: dict) -> str:
    """One line of a send-back's text, or of a round's questions, so a report stays readable."""
    if latest["text"]:
        return latest["text"].strip().splitlines()[0][:200]
    return "; ".join(f"{a['question']} {a['answer']}" for a in latest["answers"] or [])[:200]


def _count(m: dict) -> int | float:
    return m["value"] or 0


def report(store: MetricsStore, window: str, project: str, now: float | None = None) -> dict:
    """A markdown report of one project's loops and tool findings, each with its numbers, counted causes and the
    workspace file or factory setting it points to. It reads only the loop and tool answers, so it holds no number
    the endpoints do not."""
    check_project(store, project)
    loop = loops(store, window, project, "kind", now)
    tool = tools(store, window, project, "tool", now)
    ended = loop["ended_runs"]["value"]
    lines = [
        f"# Loops and tools: {project}",
        "",
        f"{ended} ended runs in the last {window}. Builds: {', '.join(b['build'] for b in loop['builds']) or 'none'}.",
    ]
    if loop["ended_runs"]["partial"] or tool["ended_runs"]["partial"]:
        lines += ["", "Some runs lack step rows or tool use, so counts here can be low."]
    findings: list[dict] = []

    lines += ["", "## Loops"]
    seen = [k for k in loop["kinds"] if _count(k["loops"])]
    if not seen:
        lines += ["", "No loops in this window."]
    for k in seen:
        count = _count(k["loops"])
        lines += [
            "",
            f"### {k['kind']}: {count} loops in {_count(k['share_of_runs']):.0%} of runs",
            "",
            f"- Time added {_hours(_count(k['time_added_ms']))}, cost added ${_count(k['cost_added_usd']):.2f}, "
            f"runs at the ceiling {_count(k['ceiling_hits'])}.",
        ]
        causes = k["causes"]["counted"]
        for c in causes:
            lines.append(f"- Cause `{c['name']}`: {c['count']}.")
        for t in k["causes"]["latest"][:3]:
            lines.append(f"- Said in {t['run_id']}: {_said(t)}")
        lines.append(f"- Points to: {k['points_to']}")
        findings.append(
            {
                "kind": "loop",
                "name": k["kind"],
                "count": count,
                "causes": causes,
                "points_to": k["points_to"],
            }
        )
        if k["kind"] == "ci_fix" and causes:
            lines.append(
                f"- Failing checks: {', '.join('`' + c['name'] + '`' for c in causes)}, "
                f"each in the verify list of the layer's `targets.yaml`."
            )

    rates = [r for r in loop["send_back_rate_per_gate"] if _count(r["send_back_rate"])]
    if rates:
        lines += ["", "## Send-backs per gate", ""]
        lines += [f"- {r['gate']}: {_count(r['send_back_rate']):.0%}" for r in rates]
    largest = loop["lead_time_per_ticket"]["largest"]
    if largest:
        lines += [
            "",
            "## Lead time",
            "",
            f"The step that takes the most time per ticket is `{largest}`.",
        ]

    lines += ["", "## Tools"]
    flagged = [r for r in tool["refusals"] if r["flag"]["flagged"]]
    if not tool["refusals"]:
        lines += ["", "No refused tool calls."]
    for r in tool["refusals"]:
        mark = f" **Flagged: {r['flag']['reason']}.**" if r["flag"]["flagged"] else ""
        lines += [
            "",
            f"- Refusal `{r['rule']}`: {_count(r['count'])} in {_count(r['runs'])} runs.{mark}",
            f"  Points to: {r['points_to']}",
        ]
    for r in flagged:
        findings.append(
            {
                "kind": "refusal",
                "name": r["rule"],
                "count": _count(r["count"]),
                "flag": r["flag"]["reason"],
                "points_to": r["points_to"],
            }
        )
    for inv in tool["inventory_against_use"]:
        unused = [t for t in inv["tools"] if t["unused"]]
        lines += [
            "",
            f"Build `{inv['build']}` holds {len(inv['tools'])} tools; unused in {inv['use_window']}:",
        ]
        lines += [f"- {t['kind']} `{t['name']}`" for t in unused] or ["- none"]
        findings += [
            {"kind": "unused", "name": t["name"], "type": t["kind"], "points_to": inv["build"]}
            for t in unused
        ]
    return {
        "project": project,
        "window": window,
        "markdown": "\n".join(lines) + "\n",
        "findings": findings,
    }

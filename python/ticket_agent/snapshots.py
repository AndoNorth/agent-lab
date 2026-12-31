"""Monthly metrics snapshots: metrics design story 9 (issue #197), docs/system-design/metrics.md.

On the first day of a month the wrapper writes the aggregates of the month that just ended to a fixed folder, so
history outlives the 30-day rows. A snapshot holds numbers and counted causes only, never a run's rows.
"""

import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from ticket_agent import loop_metrics, resource_metrics
from ticket_agent.metrics import MetricsStore, metric

log = logging.getLogger("ticket_agent.snapshots")

# A month is at most 31 days, so the 90-day window of a month's slice holds all of it and nothing else.
WINDOW = "90d"
TOP_REASONS = 5
NAME = re.compile(r"metrics-snapshot-(\d{4}-\d{2})\.json")


def month_bounds(month: str) -> tuple[float, float]:
    """The UTC start and end of `YYYY-MM`."""
    year, number = (int(p) for p in month.split("-"))
    start = datetime(year, number, 1, tzinfo=UTC)
    end = datetime(year + number // 12, number % 12 + 1, 1, tzinfo=UTC)
    return start.timestamp(), end.timestamp()


def previous_month(now: float) -> str:
    """The month before the one `now` falls in."""
    today = datetime.fromtimestamp(now, UTC)
    year, number = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return f"{year:04d}-{number:02d}"


def _paths(folder: Path, month: str) -> tuple[Path, Path]:
    return folder / f"metrics-snapshot-{month}.json", folder / f"metrics-snapshot-{month}.md"


def build(store: MetricsStore, month: str) -> tuple[dict, str]:
    """The snapshot of one month and its markdown report, read from a copy of the index cut to that month."""
    start, end = month_bounds(month)
    part = store.slice(start, end)
    flow = part.flow(WINDOW, None)
    cost = part.cost(WINDOW, "run")
    workspace = part.workspace(WINDOW)
    done = [
        r["cost_usd"] for r in part.rows("SELECT cost_usd FROM runs WHERE outcome = 'COMPLETED'")
    ]
    resources = resource_metrics.resources(part, WINDOW, "host")
    series = resources["host"]["series"]
    reasons = sorted(workspace["failure_reasons"], key=lambda r: -r["rows"]["value"])[:TOP_REASONS]
    snapshot = {
        "month": month,
        "generated_at": datetime.fromtimestamp(store.now(), UTC).isoformat(timespec="seconds"),
        "flow": {
            "runs": flow["runs"],
            "first_pass_success": flow["first_pass_success"],
            "send_backs_per_run": flow["send_backs"]["per_run"],
            "question_rounds_per_run": flow["question_rounds"]["per_run"],
            "ci_fix_attempts_per_run": flow["ci_fix_attempts"]["per_run"],
        },
        "cost": {
            "tokens": cost["tokens"],
            "cost_usd": cost["cost_usd"],
            "cost_per_run": cost["cost_per_run"],
            # A run that completed is one that merged, so this is the cost of those runs over their count.
            "cost_per_merged_pr": metric(
                round(sum(done) / len(done), 6) if done else None,
                "usd",
                "down",
                "run_json",
                merged_prs=len(done),
            ),
        },
        "workspace": {
            "preflight_failures": workspace["preflight_failures"]["count"],
            "refusals": sum(r["count"]["value"] or 0 for r in workspace["refusals"]),
            "top_failure_reasons": reasons,
        },
        "resources": {
            "host_cpu_avg_pct": metric(
                round(sum(p["cpu_pct"] for p in series) / len(series), 3) if series else None,
                "percent",
                "neither",
                "sampler",
                partial=not series,
            ),
            "host_memory_peak_bytes": metric(
                max((p["mem_bytes"] for p in series), default=None),
                "bytes",
                "neither",
                "sampler",
                partial=not series,
            ),
            "factory_cpu_share": resources["factory"]["cpu_share"],
            "factory_memory_share": resources["factory"]["memory_share"],
            "claude_share": resources["claude_share"],
        },
        "projects": {},
    }
    lines = [
        f"# Metrics for {month}",
        "",
        f"{flow['runs']['value']} runs, first-pass success {_pct(flow['first_pass_success'])}, "
        f"{snapshot['flow']['send_backs_per_run']['value']} send-backs per run.",
        f"Cost ${cost['cost_usd']['value']:.2f} over {cost['tokens']['value']} tokens; "
        f"cost per merged PR {_usd(snapshot['cost']['cost_per_merged_pr'])}.",
        "",
        "## Top failure reasons by step",
        "",
    ]
    lines += [f"- {r['step']}: {r['kind']}, {r['rows']['value']} rows" for r in reasons] or [
        "None."
    ]
    for project in loop_metrics.known_projects(part):
        report = loop_metrics.report(part, WINDOW, project, period=month)
        snapshot["projects"][project] = report
        # Each report opens with a top heading, which sits one level down in the month's page.
        lines += ["", re.sub(r"^#", "##", report["markdown"], flags=re.M)]
    return snapshot, "\n".join(lines) + "\n"


def _pct(m: dict) -> str:
    return "none" if m["value"] is None else f"{m['value']:.0%}"


def _usd(m: dict) -> str:
    return "none" if m["value"] is None else f"${m['value']:.2f}"


def exists(folder: Path, month: str) -> bool:
    return _paths(folder, month)[0].exists()


def write_due(store: MetricsStore, folder: Path) -> float | None:
    """Writes the snapshot of the month just ended when it is missing and the index holds runs of that month.

    Returns the start of that month when its snapshot is still missing, so the prune keeps its rows; None when it
    exists or there is nothing to snapshot.
    """
    month = previous_month(store.now())
    start, end = month_bounds(month)
    if exists(folder, month):
        return None
    if not store.rows(
        "SELECT 1 FROM runs WHERE recorded_ts >= ? AND recorded_ts < ?", (start, end)
    ):
        return None
    try:
        snapshot, markdown = build(store, month)
        folder.mkdir(parents=True, exist_ok=True)
        json_path, md_path = _paths(folder, month)
        md_path.write_text(markdown)
        # The JSON is written last, by rename, because its presence is what says the snapshot is complete.
        tmp = json_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot, indent=2))
        tmp.replace(json_path)
    except Exception:
        log.exception("metrics snapshot of %s failed", month)
        return start
    log.info("metrics snapshot of %s written to %s", month, folder)
    return None


def latest(folder: Path) -> dict | None:
    """The newest snapshot's month, report and JSON, or None when there is none."""
    months = sorted(
        m.group(1) for p in folder.glob("metrics-snapshot-*.json") if (m := NAME.fullmatch(p.name))
    )
    if not months:
        return None
    json_path, md_path = _paths(folder, months[-1])
    return {
        "month": months[-1],
        "report": md_path.read_text() if md_path.exists() else "",
        "snapshot": json.loads(json_path.read_text()),
    }

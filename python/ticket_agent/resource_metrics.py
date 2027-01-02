"""Resource metrics: the lab host's CPU and memory, the factory's share and the Claude share.

The sampler (`ticket_agent.sampler`) posts one report every 15 seconds and this module stores it in `samples`, folds
each hour into `rollups` and answers `GET /metrics/resources`. The groups, formulas and rules are in
docs/system-design/metrics.md, "1. Resources".
"""

from collections import defaultdict
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from ticket_agent.metrics import InvalidQuery, MetricsStore, metric, window_s

BY = ("host", "run")
HOST = "host"
# A host that has not reported for this long is offline. The sampler reports every 15 seconds.
OFFLINE_S = 60
# A window up to a day is read from raw samples, bucketed to its step. A longer one is read from the hourly rollups,
# because raw samples are kept for a shorter time.
RAW_WINDOWS = {"1h": 15, "24h": 300}


class HostReading(BaseModel):
    method: str = Field(max_length=32)
    cpu_pct: float = Field(ge=0, le=100)
    mem_bytes: int = Field(ge=0)
    mem_total_bytes: int = Field(gt=0)


class ScopeReading(BaseModel):
    scope: str = Field(min_length=1, max_length=256)
    run_id: str | None = Field(default=None, max_length=256)
    method: str = Field(max_length=32)
    cpu_pct: float = Field(ge=0, le=100)
    mem_bytes: int = Field(ge=0)


class ClaudeBucket(BaseModel):
    hour_ts: int
    tokens: int = Field(ge=0)


class ClaudeReading(BaseModel):
    buckets: list[ClaudeBucket] = Field(default_factory=list, max_length=24 * 90)
    partial: bool = False


class Report(BaseModel):
    """One sampler report: the whole computer, each factory scope, and the other Claude Code tokens since the last."""

    at: float
    host: HostReading
    scopes: list[ScopeReading] = Field(default_factory=list, max_length=1000)
    claude: ClaudeReading | None = None


def ingest(store: MetricsStore, report: Report) -> dict:
    """Stores one report and refolds the hour it falls in. A report with the same time replaces the earlier one."""
    partial = None if report.claude is None else int(report.claude.partial)
    statements: list[tuple[str, tuple]] = [
        (
            "INSERT OR REPLACE INTO samples VALUES (?, ?, NULL, ?, ?, ?, ?, ?)",
            (
                report.at,
                HOST,
                report.host.method,
                report.host.cpu_pct,
                report.host.mem_bytes,
                report.host.mem_total_bytes,
                partial,
            ),
        )
    ]
    statements += [
        (
            "INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)",
            (report.at, s.scope, s.run_id, s.method, s.cpu_pct, s.mem_bytes),
        )
        for s in report.scopes
    ]
    for bucket in report.claude.buckets if report.claude else []:
        statements.append(
            (
                "INSERT INTO claude_other VALUES (?, ?)"
                " ON CONFLICT (hour_ts) DO UPDATE SET tokens = tokens + excluded.tokens",
                (bucket.hour_ts // 3600 * 3600, bucket.tokens),
            )
        )
    hour = int(report.at // 3600) * 3600
    statements.append(
        (
            "INSERT OR REPLACE INTO rollups"
            " SELECT ?, scope, MAX(run_id), MAX(method), COUNT(*), AVG(cpu_pct), MAX(cpu_pct),"
            " AVG(mem_bytes), MAX(mem_bytes) FROM samples WHERE ts >= ? AND ts < ? GROUP BY scope",
            (hour, hour, hour + 3600),
        )
    )
    store.write(statements)
    return {"scopes": len(report.scopes)}


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds")


def _points(store: MetricsStore, window: str, since: float) -> list[dict]:
    """Every scope's reading in the window as `{ts, scope, run_id, method, cpu, mem, cpu_max, mem_max}`."""
    step = RAW_WINDOWS.get(window)
    if step is None:
        rows = store.rows(
            "SELECT hour_ts AS ts, scope, run_id, method, cpu_avg AS cpu, mem_avg AS mem, cpu_max,"
            " mem_max FROM rollups WHERE hour_ts >= ?"
            " ORDER BY hour_ts",
            (int(since // 3600) * 3600,),
        )
        return [dict(r) for r in rows]
    buckets: dict[tuple[int, str], list] = defaultdict(list)
    for r in store.rows(
        "SELECT * FROM samples WHERE ts >= ? ORDER BY ts",
        (since,),
    ):
        buckets[(int(r["ts"] // step) * step, r["scope"])].append(r)
    out = []
    for (ts, scope), rows in sorted(buckets.items()):
        out.append(
            {
                "ts": ts,
                "scope": scope,
                "run_id": rows[0]["run_id"],
                "method": rows[-1]["method"],
                "cpu": sum(r["cpu_pct"] for r in rows) / len(rows),
                "mem": sum(r["mem_bytes"] for r in rows) / len(rows),
                "cpu_max": max(r["cpu_pct"] for r in rows),
                "mem_max": max(r["mem_bytes"] for r in rows),
            }
        )
    return out


def _share(part: float, whole: float) -> float | None:
    return round(min(max(part / whole, 0.0), 1.0), 4) if whole > 0 else None


def _claude_share(store: MetricsStore, since: float) -> dict:
    """The factory's Claude tokens over those plus the other Claude Code tokens on the host.

    The factory's are the step rows whose model is a Claude model, so a local model routed through the gateway is left
    out. The other tokens come from the sampler's reading of the host's session logs, by the hour, so a window starts
    at the hour its first minute falls in.
    """
    factory = store.rows(
        "SELECT COALESCE(SUM(s.tokens), 0) AS n FROM steps s JOIN runs r USING (run_id)"
        " WHERE r.recorded_ts >= ? AND LOWER(COALESCE(s.model, '')) LIKE 'claude%'",
        (since,),
    )[0]["n"]
    other = store.rows(
        "SELECT COALESCE(SUM(tokens), 0) AS n FROM claude_other WHERE hour_ts >= ?",
        (int(since // 3600) * 3600,),
    )[0]["n"]
    seen = store.rows(
        "SELECT COUNT(*) AS n, COALESCE(SUM(claude_partial IS NULL OR claude_partial = 1), 0) AS bad"
        " FROM samples WHERE scope = ? AND ts >= ?",
        (HOST, since),
    )[0]
    # Partial when the sampler has not reported, or a report came without a log reading or with an unreadable part.
    partial = seen["n"] == 0 or seen["bad"] > 0
    return metric(
        _share(factory, factory + other),
        "share",
        "neither",
        "step_rows",
        partial=partial,
        factory_tokens=factory,
        other_tokens=other,
    )


def sampler_state(store: MetricsStore) -> tuple[float | None, bool]:
    """The time of the host's last report, and whether it is recent enough to count as online."""
    last = store.rows("SELECT MAX(ts) AS ts FROM samples WHERE scope = ?", (HOST,))[0]["ts"]
    return last, last is not None and store.now() - last <= OFFLINE_S


def run_resources(store: MetricsStore, run_id: str, ended: bool) -> dict:
    """A run's `resource_peak` and the `sampler` state, for `GET /runs/{run_id}/metrics`.

    The peak is built as `by=run` builds it for `window=1h`: each scope's maximum in a 15 s slot, summed across the run's
    scopes in that slot, then the highest slot for CPU and for memory. `by=run` at 24h or longer uses coarser slots and
    can answer higher. Hours whose raw samples were pruned come from the rollups, at hourly slots. A run in flight is
    `partial` while the sampler is offline, since readings after the last report are missing. An ended run's peak is never
    marked partial, even when the sampler missed part of its span.
    """
    _, online = sampler_state(store)
    raw = store.rows("SELECT * FROM samples WHERE run_id = ? ORDER BY ts", (run_id,))
    first_raw = raw[0]["ts"] if raw else float("inf")
    rolled = store.rows(
        "SELECT hour_ts, scope, method, cpu_max, mem_max FROM rollups"
        " WHERE run_id = ? AND hour_ts + 3600 <= ?",
        (run_id, first_raw),
    )
    scopes: dict[tuple[float, str], list] = {}
    for r in raw:
        slot = scopes.setdefault((int(r["ts"] // 15) * 15, r["scope"]), [0.0, 0, set()])
        slot[0] = max(slot[0], r["cpu_pct"])
        slot[1] = max(slot[1], r["mem_bytes"])
        slot[2].add(r["method"])
    for r in rolled:
        scopes[(r["hour_ts"], r["scope"])] = [r["cpu_max"], r["mem_max"], {r["method"]}]
    slots: dict[float, list] = {}
    for (ts, _), (cpu, mem, methods) in scopes.items():
        slot = slots.setdefault(ts, [0.0, 0, set()])
        slot[0] += cpu
        slot[1] += mem
        slot[2] |= methods
    peak = None
    if slots:
        partial = not ended and not online
        peak = {
            "cpu_pct": metric(
                round(max(s[0] for s in slots.values()), 3),
                "percent",
                "down",
                "sampler",
                partial=partial,
            ),
            "mem_bytes": metric(
                max(s[1] for s in slots.values()), "bytes", "down", "sampler", partial=partial
            ),
            "methods": sorted(set().union(*(s[2] for s in slots.values()))),
        }
    return {"resource_peak": peak, "sampler": "online" if online else "offline"}


def resources(store: MetricsStore, window: str, by: str = "host") -> dict:
    """Host series, factory series and, for `by=run`, each run's series, with the shares and the sampling method."""
    since = store.now() - window_s(window)
    if by not in BY:
        raise InvalidQuery("invalid_by", BY)
    last, online = sampler_state(store)
    points = _points(store, window, since)
    host_pts = [p for p in points if p["scope"] == HOST]
    scope_pts = [p for p in points if p["scope"] != HOST]

    def host_point(p: dict) -> dict:
        return {
            "at": _iso(p["ts"]),
            "cpu_pct": round(p["cpu"], 3),
            "mem_bytes": round(p["mem"]),
            "method": p["method"],
        }

    factory: dict[int, dict] = {}
    runs: dict[str, dict[int, dict]] = defaultdict(dict)
    for p in scope_pts:
        for target in (factory, *([runs[p["run_id"]]] if p["run_id"] and by == "run" else [])):
            slot = target.setdefault(
                p["ts"], {"cpu": 0.0, "mem": 0.0, "cpu_max": 0.0, "mem_max": 0, "methods": set()}
            )
            slot["cpu"] += p["cpu"]
            slot["mem"] += p["mem"]
            # Scopes peak at different moments, so the sum of their peaks bounds the peak from above.
            slot["cpu_max"] += p["cpu_max"]
            slot["mem_max"] += p["mem_max"]
            slot["methods"].add(p["method"])

    def series(slots: dict[int, dict]) -> list[dict]:
        return [
            {
                "at": _iso(ts),
                "cpu_pct": round(s["cpu"], 3),
                "mem_bytes": round(s["mem"]),
                "methods": sorted(s["methods"]),
            }
            for ts, s in sorted(slots.items())
        ]

    host_cpu = sum(p["cpu"] for p in host_pts)
    host_mem = sum(p["mem"] for p in host_pts)
    host_ts = {p["ts"] for p in host_pts}
    factory_cpu = sum(s["cpu"] for ts, s in factory.items() if ts in host_ts)
    factory_mem = sum(s["mem"] for ts, s in factory.items() if ts in host_ts)
    gap = not host_pts
    latest = host_pts[-1] if host_pts else None
    answer = {
        "window": window,
        "by": by,
        "sampler": "online" if online else "offline",
        "last_report_at": _iso(last) if last is not None else None,
        "host": {
            "cpu": metric(
                round(latest["cpu"], 3) if latest else None,
                "percent",
                "neither",
                "sampler",
                partial=gap,
            ),
            "memory": metric(
                round(latest["mem"]) if latest else None, "bytes", "neither", "sampler", partial=gap
            ),
            "series": [host_point(p) for p in host_pts],
        },
        "factory": {
            "cpu_share": metric(
                _share(factory_cpu, host_cpu), "share", "neither", "sampler", partial=gap
            ),
            "memory_share": metric(
                _share(factory_mem, host_mem), "share", "neither", "sampler", partial=gap
            ),
            "series": series(factory),
        },
        "claude_share": _claude_share(store, since),
    }
    if by == "run":
        answer["runs"] = [
            {
                "run_id": run_id,
                "peak": {
                    "cpu_pct": round(max(s["cpu_max"] for s in slots.values()), 3),
                    "mem_bytes": max(s["mem_max"] for s in slots.values()),
                },
                "series": series(slots),
            }
            for run_id, slots in sorted(runs.items())
        ]
    return answer

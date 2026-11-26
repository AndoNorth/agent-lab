"""Pins the commit a shaped run works from, read from the repo mirror the operator keeps current.

The runner never fetches from the code host here: the mirror is synced by the operator, who holds the code host token,
so a stale mirror fails the run with the sync instruction and the run never goes stale silently.
"""

import time
from datetime import UTC, datetime
from pathlib import Path

import targets
from agent_runner.gitops import GitError, git

STAMP = ".last-sync"


class PrepareError(Exception):
    """The run cannot start from this mirror. `reason` is a short code and the message says what to do."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


async def prepare(mirror_root: Path, target_id: str, max_age_h: float) -> dict:
    """The commit to pin for a target, or a skip when the target is not served from a mirror."""
    tgt = targets.load().get(target_id)
    if not tgt.mirror:
        return {"skipped": "the target has no mirror, so there is no commit to pin"}
    mirror = mirror_root / f"{tgt.mirror}.git"
    if not mirror.is_dir():
        raise PrepareError(
            "mirror_missing",
            f"the mirror for target {tgt.id} is not available. Run the mirror sync, then start the run again.",
        )
    try:
        synced = (mirror_root / STAMP).stat().st_mtime
    except FileNotFoundError:
        raise PrepareError(
            "mirror_stale",
            "the mirrors have never been synced. Run the mirror sync, then start the run again.",
        ) from None
    age_h = max(time.time() - synced, 0) / 3600
    if age_h > max_age_h:
        raise PrepareError(
            "mirror_stale",
            f"the mirror sync is {age_h:.0f} hours old and the limit is {max_age_h:g}. "
            "Run the mirror sync, then start the run again.",
        )
    ref = f"refs/heads/{tgt.base}" if tgt.base else "HEAD"
    try:
        sha = (await git(["rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=mirror)).strip()
    except GitError as err:
        raise PrepareError(
            "mirror_unreadable", f"the mirror for target {tgt.id} has no commit on {ref}: {err}"
        ) from err
    return {
        "base_sha": sha,
        "ref": ref,
        "synced_at": datetime.fromtimestamp(synced, UTC).isoformat(timespec="seconds"),
        "age_h": round(age_h, 2),
    }

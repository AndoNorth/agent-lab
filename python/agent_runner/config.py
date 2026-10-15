import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    jobs_dir: Path
    git_clone_url: str
    git_username: str
    git_token: str
    harness: str
    model_implement: str
    canned_patch_dir: Path
    poller_grace_s: float
    max_jobs: int
    retention_s: float

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            jobs_dir=Path(os.environ.get("JOBS_DIR", "/jobs")),
            git_clone_url=os.environ.get("GIT_CLONE_URL", ""),
            git_username=os.environ.get("GIT_USERNAME", "x-access-token"),
            git_token=os.environ.get("GIT_TOKEN", ""),
            harness=os.environ.get("HARNESS", "fake"),
            model_implement=os.environ.get("MODEL_IMPLEMENT", "mock/fixed"),
            canned_patch_dir=Path(os.environ.get("CANNED_PATCH_DIR", "/seeds/canned-patches")),
            # Longer than the heartbeat timeout plus a worker restart, so a short outage kills no healthy job.
            poller_grace_s=float(os.environ.get("POLLER_GRACE_S", "300")),
            max_jobs=int(os.environ.get("RUNNER_MAX_JOBS", "2")),
            # How long a lost job or a failed push keeps its directory, so a person can recover the edits.
            retention_s=float(os.environ.get("JOB_RETENTION_S", str(24 * 3600))),
        )

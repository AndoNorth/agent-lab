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
    # The unprivileged user the harness process runs as, so it cannot read the runner's own environment
    # (and so the git token). None keeps the runner's user, which is for tests and the `fake` harness.
    # The inference gateway's URL. Empty sends the harness straight to its model server, which is for tests.
    inference_url: str = ""
    # The wrapper that holds per-run secret handles, and the key its redeem route needs. Empty disables redeeming.
    wrapper_url: str = ""
    # Opens only the wrapper routes that redeem a token handle. The runner holds no other key.
    redeem_key: str = ""
    harness_uid: int | None = None
    harness_gid: int | None = None
    # Where bare mirrors of the target repos are mounted, and the code host a target's project path is cloned from.
    mirror_root: Path = Path("/mirrors")
    git_host_url: str = "https://gitlab.com"
    # Model turns a harness session may take, for harnesses that can enforce it. 0 leaves it to the timeout.
    max_turns: int = 100
    # Where run artifacts are kept, and the key the worker writes engine artifacts with. It is not the integration key,
    # so the runner holds nothing broader. Past artifact_warn_days the runner warns about a run and deletes nothing.
    artifacts_dir: Path = Path("/artifacts")
    artifact_key: str = ""
    artifact_warn_days: float = 90.0
    # How the engine exports a figure's draw.io source to an image: docker, fake or a program (agent_runner/figures.py).
    drawio_export: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            jobs_dir=Path(os.environ.get("SFCT_JOBS_DIR", "/jobs")),
            git_clone_url=os.environ.get("SFCT_GIT_CLONE_URL", ""),
            git_username=os.environ.get("SFCT_GIT_USERNAME", "x-access-token"),
            git_token=os.environ.get("SFCT_GIT_TOKEN", ""),
            harness=os.environ.get("SFCT_HARNESS", "fake"),
            model_implement=os.environ.get("SFCT_MODEL_IMPLEMENT", "mock/fixed"),
            canned_patch_dir=Path(os.environ.get("SFCT_CANNED_PATCH_DIR", "/seeds/canned-patches")),
            # Longer than the heartbeat timeout plus a worker restart, so a short outage kills no healthy job.
            poller_grace_s=float(os.environ.get("SFCT_POLLER_GRACE_S", "300")),
            max_jobs=int(os.environ.get("SFCT_RUNNER_MAX_JOBS", "2")),
            # How long a lost job or a failed push keeps its directory, so a person can recover the edits.
            retention_s=float(os.environ.get("SFCT_JOB_RETENTION_S", str(24 * 3600))),
            inference_url=os.environ.get("SFCT_INFERENCE_URL", ""),
            wrapper_url=os.environ.get("SFCT_WRAPPER_URL", ""),
            redeem_key=os.environ.get("SFCT_REDEEM_KEY", ""),
            mirror_root=Path(os.environ.get("SFCT_MIRROR_ROOT", "/mirrors")),
            git_host_url=os.environ.get("SFCT_GIT_HOST_URL", "https://gitlab.com").rstrip("/"),
            max_turns=int(os.environ.get("SFCT_RUNNER_MAX_TURNS", "100")),
            artifacts_dir=Path(os.environ.get("SFCT_ARTIFACTS_DIR", "/artifacts")),
            artifact_key=os.environ.get("SFCT_ARTIFACT_KEY", ""),
            artifact_warn_days=float(os.environ.get("SFCT_ARTIFACT_WARN_DAYS", "90")),
            drawio_export=os.environ.get("SFCT_DRAWIO_EXPORT", ""),
            harness_uid=int(os.environ["SFCT_HARNESS_UID"])
            if os.environ.get("SFCT_HARNESS_UID")
            else None,
            harness_gid=int(
                os.environ.get("SFCT_HARNESS_GID") or os.environ.get("SFCT_HARNESS_UID") or 0
            )
            or None,
        )

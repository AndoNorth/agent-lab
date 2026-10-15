import asyncio
import os
import shutil
import stat
from collections.abc import Awaitable, Callable
from pathlib import Path

from agent_runner.gitops import Credentials, GitError, git
from agent_runner.models import FileChange

AUTHOR = ["-c", "user.name=ticket-agent", "-c", "user.email=ticket-agent@users.noreply.github.com"]
PUSH_BACKOFF_S = (1.0, 3.0)


class UnsafeWorkspace(Exception):
    """The agent left something in its workspace that must not be published."""


async def clone_branch(url: str, base: str, branch: str, publish: Path, creds: Credentials | None) -> int:
    """Clones into `publish` on `branch`, created from `base` when absent. Returns the commits ahead of the base."""
    await git(["clone", "--no-tags", "--quiet", url, str(publish)], creds=creds)
    try:
        await git(["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}"], cwd=publish)
    except GitError as err:
        raise GitError(f"the base branch {base} does not exist in the remote") from err
    try:
        await git(["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"], cwd=publish)
        await git(["checkout", "--quiet", "-B", branch, f"origin/{branch}"], cwd=publish)
    except GitError:
        await git(["checkout", "--quiet", "-b", branch, f"origin/{base}"], cwd=publish)
    return await commits_ahead(publish, base)


async def commits_ahead(publish: Path, base: str) -> int:
    return int((await git(["rev-list", "--count", f"origin/{base}..HEAD"], cwd=publish)).strip())


async def head_sha(publish: Path) -> str:
    return (await git(["rev-parse", "HEAD"], cwd=publish)).strip()


async def tip_has_job(publish: Path, job_id: str) -> bool:
    """True when the branch tip was published by this job, so a retry must not run the harness again."""
    out = await git(["log", "-1", "--format=%(trailers:key=Job-Id,valueonly)"], cwd=publish)
    return job_id in out.split()


async def make_workspace(publish: Path, workspace: Path) -> None:
    """A local clone of the publish directory with its remote removed, so the workspace holds no credential."""
    await git(["clone", "--quiet", "--no-hardlinks", str(publish), str(workspace)])
    await git(["remote", "remove", "origin"], cwd=workspace)


def _files(root: Path) -> dict[str, Path]:
    """Every regular file under root outside .git. A symlink or special file is refused."""
    found: dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        if Path(dirpath) == root and ".git" in dirnames:
            dirnames.remove(".git")
        for name in [*dirnames, *filenames]:
            path = Path(dirpath) / name
            mode = path.lstat().st_mode
            rel = str(path.relative_to(root))
            if stat.S_ISLNK(mode):
                raise UnsafeWorkspace(f"the workspace contains a symlink: {rel}")
            if stat.S_ISREG(mode):
                found[rel] = path
            elif not stat.S_ISDIR(mode):
                raise UnsafeWorkspace(f"the workspace contains a special file: {rel}")
    return found


def mirror(workspace: Path, publish: Path) -> None:
    """Copies the workspace files into the publish directory, as regular files only, mirroring deletions."""
    wanted = _files(workspace)
    for rel, path in _files(publish).items():
        if rel not in wanted:
            path.unlink()
    for rel, path in wanted.items():
        target = publish / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        target.chmod(0o755 if path.stat().st_mode & stat.S_IXUSR else 0o644)


def parse_numstat(output: str) -> list[FileChange]:
    changes = []
    for row in output.splitlines():
        added, deleted, path = row.split("\t", 2)
        # A binary file shows `-` for both counts.
        changes.append(
            FileChange(path=path, additions=int(added) if added.isdigit() else 0, deletions=int(deleted) if deleted.isdigit() else 0)
        )
    return changes


async def stage(publish: Path) -> list[FileChange]:
    await git(["add", "--all"], cwd=publish)
    return parse_numstat(await git(["diff", "--cached", "--numstat"], cwd=publish))


async def commit(publish: Path, message: str, job_id: str) -> str:
    await git([*AUTHOR, "commit", "--quiet", "-m", message, "-m", f"Job-Id: {job_id}"], cwd=publish)
    return await head_sha(publish)


async def push(
    publish: Path, branch: str, creds: Credentials | None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Pushes the branch, three tries with backoff. A rejected credential is raised at once."""
    for attempt in range(3):
        try:
            await git(["push", "--quiet", "origin", f"HEAD:refs/heads/{branch}"], cwd=publish, creds=creds)
            return
        except GitError as err:
            if err.auth or attempt == 2:
                raise
            await sleep(PUSH_BACKOFF_S[attempt])

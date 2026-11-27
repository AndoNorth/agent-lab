import asyncio
import os
import re
import shutil
import stat
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path

from agent_runner.gitops import Credentials, GitError, git
from agent_runner.models import FileChange

AUTHOR = ["-c", "user.name=ticket-agent", "-c", "user.email=ticket-agent@users.noreply.github.com"]
PUSH_BACKOFF_S = (1.0, 3.0)


class UnsafeWorkspace(Exception):
    """The agent left something in its workspace that must not be published."""


async def clone_branch(
    url: str,
    base: str,
    branch: str,
    publish: Path,
    creds: Credentials | None,
    upstream: str | None = None,
) -> int:
    """Clones into `publish` on `branch`, created from `base` when absent. Returns the commits ahead of the base.

    With `upstream`, `url` is a local mirror used for the bulk of the objects, and `origin` is then pointed at the real
    remote. The base and the branch are fetched from it, so the work starts from the latest base and a rework round finds
    the branch an earlier round pushed, and every push goes to the real remote.
    """
    await git(
        ["clone", "--no-tags", "--quiet", url, str(publish)], creds=None if upstream else creds
    )
    if upstream:
        await git(["remote", "set-url", "origin", upstream], cwd=publish)
        await git(
            [
                "fetch",
                "--no-tags",
                "--quiet",
                "origin",
                f"+refs/heads/{base}:refs/remotes/origin/{base}",
            ],
            cwd=publish,
            creds=creds,
        )
        try:
            await git(
                [
                    "fetch",
                    "--no-tags",
                    "--quiet",
                    "origin",
                    f"+refs/heads/{branch}:refs/remotes/origin/{branch}",
                ],
                cwd=publish,
                creds=creds,
            )
        except GitError:
            pass  # No earlier round pushed this branch.
    try:
        await git(["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}"], cwd=publish)
    except GitError as err:
        raise GitError(f"the base branch {base} does not exist in the remote") from err
    try:
        await git(
            ["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}"], cwd=publish
        )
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


async def clone_at(url: str, ref: str, dest: Path, creds: Credentials | None = None) -> str:
    """Clones `url` into `dest` and detaches at `ref`, a commit or a branch of the clone. Returns the commit.

    `creds` is for a remote URL. A local mirror needs none.
    """
    await git(["clone", "--no-tags", "--quiet", url, str(dest)], creds=creds)
    await git(["checkout", "--quiet", "--detach", ref], cwd=dest)
    return (await git(["rev-parse", "HEAD"], cwd=dest)).strip()


async def make_workspace(publish: Path, workspace: Path, workdir: str = "") -> None:
    """A local clone of the publish directory with its remote removed, so the workspace holds no credential.

    With a working directory the checkout is sparse: the files at the repo root and in the directories above the working
    directory, plus everything below it. A large repo then stages only what the run can change, and `mirror` copies back
    only that scope.
    """
    if not workdir:
        await git(["clone", "--quiet", "--no-hardlinks", str(publish), str(workspace)])
    else:
        await git(
            ["clone", "--quiet", "--no-hardlinks", "--no-checkout", str(publish), str(workspace)]
        )
        await git(["sparse-checkout", "set", "--cone", "--", workdir], cwd=workspace)
        await git(["checkout", "--quiet"], cwd=workspace)
    await git(["remote", "remove", "origin"], cwd=workspace)


def in_scope(rel: str, workdir: str) -> bool:
    """True for a repo relative path a sparse workspace holds: below the working directory, or a file in a directory above it."""
    if not workdir:
        return True
    parent = rel.rpartition("/")[0]
    return (
        rel.startswith(workdir + "/")
        or parent == ""
        or workdir == parent
        or workdir.startswith(parent + "/")
    )


def chown_tree(root: Path, uid: int, gid: int) -> None:
    """Gives the workspace to the harness user. Symlinks are changed themselves and never followed."""
    os.chown(root, uid, gid, follow_symlinks=False)
    for dirpath, dirnames, filenames in os.walk(root):
        for name in [*dirnames, *filenames]:
            os.chown(Path(dirpath) / name, uid, gid, follow_symlinks=False)


def _entries(root: Path) -> dict[str, Path]:
    """Every non-directory entry under root outside .git, symlinks included and never followed."""
    found: dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        if Path(dirpath) == root and ".git" in dirnames:
            dirnames.remove(".git")
        for name in [*dirnames, *filenames]:
            path = Path(dirpath) / name
            if not stat.S_ISDIR(path.lstat().st_mode):
                found[str(path.relative_to(root))] = path
    return found


def _unchanged_symlink(path: Path, tracked: Path | None) -> bool:
    return (
        tracked is not None and tracked.is_symlink() and os.readlink(tracked) == os.readlink(path)
    )


def mirror(workspace: Path, publish: Path, workdir: str = "") -> None:
    """Copies the workspace files into the publish directory, mirroring deletions inside the working directory scope.

    Symlinks and special files are refused unless the repo already tracks the same symlink unchanged.
    """
    wanted = _entries(workspace)
    tracked = _entries(publish)
    copies = {}
    for rel, path in wanted.items():
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            if not _unchanged_symlink(path, tracked.get(rel)):
                raise UnsafeWorkspace(f"the workspace contains a new or changed symlink: {rel}")
        elif stat.S_ISREG(mode):
            copies[rel] = path
        else:
            raise UnsafeWorkspace(f"the workspace contains a special file: {rel}")
    for rel, path in tracked.items():
        if rel not in wanted and in_scope(rel, workdir):
            path.unlink()
    for rel, path in copies.items():
        target = publish / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            target.unlink()
        shutil.copyfile(path, target)
        target.chmod(0o755 if path.stat().st_mode & stat.S_IXUSR else 0o644)


def parse_numstat(output: str) -> list[FileChange]:
    changes = []
    for row in output.splitlines():
        added, deleted, path = row.split("\t", 2)
        # A binary file shows `-` for both counts.
        changes.append(
            FileChange(
                path=path,
                additions=int(added) if added.isdigit() else 0,
                deletions=int(deleted) if deleted.isdigit() else 0,
            )
        )
    return changes


async def stage(publish: Path) -> list[FileChange]:
    await git(["add", "--all"], cwd=publish)
    return parse_numstat(await git(["diff", "--cached", "--numstat"], cwd=publish))


_ANTHROPIC_KEY = re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")


async def staged_secret(publish: Path, secrets: Iterable[str]) -> str | None:
    """What the staged content leaks, as a label that never holds the value, or None when it is clean.

    Only added lines count. `secrets` are values this job must never commit (the run token, the runner's own
    credentials), and an Anthropic key pattern is refused whether or not it is one of them."""
    added = [
        line[1:]
        for line in (await git(["diff", "--cached", "--text", "-U0"], cwd=publish)).splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    text = "\n".join(added)
    for secret in secrets:
        if len(secret) >= 8 and secret in text:
            return "a secret value of this run"
    return "an Anthropic key" if _ANTHROPIC_KEY.search(text) else None


async def commit(publish: Path, message: str, job_id: str) -> str:
    await git([*AUTHOR, "commit", "--quiet", "-m", message, "-m", f"Job-Id: {job_id}"], cwd=publish)
    return await head_sha(publish)


async def push(
    publish: Path,
    branch: str,
    creds: Credentials | None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Pushes the branch, three tries with backoff. A rejected credential is raised at once."""
    for attempt in range(3):
        try:
            await git(
                ["push", "--quiet", "origin", f"HEAD:refs/heads/{branch}"], cwd=publish, creds=creds
            )
            return
        except GitError as err:
            if err.auth or attempt == 2:
                raise
            await sleep(PUSH_BACKOFF_S[attempt])

"""Creates the bare repo and the MR directory the local code host serves.

    python -m local_backend.seed --root /local-git --sandbox /seeds/sandbox-package --repo-uid 10001 --mrs-uid 1000

It runs once as root in a one-shot container, and again harmlessly: an existing repo keeps its commits and
only gets its owner, its modes and its hook set again.
"""

import argparse
import asyncio
import os
import shutil
import tempfile
from pathlib import Path

from agent_runner.gitops import GitError, git

# Pushes to the base branch are what the hook refuses: it is the local form of branch protection. A person
# merges by working in the repo directly, which the hook does not see.
PRE_RECEIVE = """#!/bin/sh
base="$(git symbolic-ref HEAD)"
while read -r old new ref; do
  if [ "$ref" = "$base" ]; then
    echo "rejected: $ref is the base branch of this repo. Push a branch and merge it by hand." >&2
    exit 1
  fi
done
"""
SEED_AUTHOR = ["-c", "user.name=ticket-agent seed", "-c", "user.email=seed@example.invalid"]


async def seed(root: Path, sandbox: Path, repo_uid: int, mrs_uid: int, base: str = "main") -> None:
    repo, mrs = root / "repo.git", root / "mrs"
    repo.mkdir(parents=True, exist_ok=True)
    mrs.mkdir(exist_ok=True)
    if not (repo / "HEAD").exists():
        await git(["init", "--quiet", "--bare", "-b", base, str(repo)])
    try:
        await git(["rev-parse", "--verify", "--quiet", f"refs/heads/{base}"], cwd=repo)
    except GitError:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            shutil.copytree(
                sandbox, work, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".git")
            )
            await git(["init", "--quiet", "-b", base], cwd=work)
            await git(["add", "--all"], cwd=work)
            await git(
                [
                    *SEED_AUTHOR,
                    "commit",
                    "--quiet",
                    "-m",
                    "Initial commit: the acme sample package",
                ],
                cwd=work,
            )
            await git(["push", "--quiet", str(repo), base], cwd=work)
    hook = repo / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(PRE_RECEIVE)
    hook.chmod(0o755)
    # The runner owns the repo and nobody else may write it, which is what keeps a harness process running as
    # another user out of it. The MR records belong to the service that writes them.
    for top, uid in ((repo, repo_uid), (mrs, mrs_uid)):
        for path in [top, *top.rglob("*")]:
            os.chown(path, uid, -1, follow_symlinks=False)
            if not path.is_symlink():
                path.chmod(path.stat().st_mode & ~0o022)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--sandbox", type=Path, required=True)
    parser.add_argument("--repo-uid", type=int, required=True, help="the user the runner pushes as")
    parser.add_argument(
        "--mrs-uid", type=int, required=True, help="the user the local-backend service runs as"
    )
    args = parser.parse_args()
    asyncio.run(seed(args.root, args.sandbox, args.repo_uid, args.mrs_uid))
    print(f"seeded {args.root}")

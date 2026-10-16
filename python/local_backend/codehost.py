import json
import re
import threading
from pathlib import Path

from agent_runner.gitops import GitError, git
from local_backend.util import PortError, atomic_write, now, upsert_comment

BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,200}")
# Same caps as the GitHub backend's digest, so the plan prompt sees the same amount of repo from either.
SKIP = re.compile(
    r"(^|/)(node_modules|\.git|__pycache__|\.venv|venv|dist|build|\.pytest_cache)(/|$)"
)
MAX_FILES, MAX_HINTS, MAX_TEXT = 300, 5, 4000


def valid_branch(name: str) -> bool:
    return (
        bool(BRANCH.fullmatch(name))
        and ".." not in name
        and not name.startswith(("-", "/"))
        and not name.endswith(("/", ".lock"))
    )


class LocalCodeHost:
    """A bare repo (`repo.git`, which the runner clones and pushes to) and one JSON file per MR (`mrs/`).

    The MR records live apart from the repo, because the runner mounts only `repo.git`: nothing the harness
    can reach holds them. This service only reads the repo, and a person merges by working in it directly.
    """

    def __init__(self, root: Path) -> None:
        self.repo = root / "repo.git"
        self.mrs = root / "mrs"
        self._lock = threading.Lock()

    async def _git(self, *args: str) -> str:
        return await git([*args], cwd=self.repo)

    async def _ok(self, *args: str) -> bool:
        try:
            await self._git(*args)
            return True
        except GitError:
            return False

    async def _default_branch(self) -> str:
        try:
            return (await self._git("symbolic-ref", "--short", "HEAD")).strip()
        except GitError as err:
            raise PortError(
                500, f"the bare repo {self.repo} is missing or has no HEAD: {err}"
            ) from err

    async def _tip(self, branch: str) -> str | None:
        try:
            return (
                await self._git(
                    "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"
                )
            ).strip()
        except GitError:
            return None

    def _path(self, mr_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", mr_id):
            raise PortError(400, "mr_id is not a valid id")
        return self.mrs / f"{mr_id}.json"

    def _read(self, mr_id: str) -> dict:
        try:
            return json.loads(self._path(mr_id).read_text())
        except FileNotFoundError as err:
            raise PortError(404, f"no merge request {mr_id}") from err

    def _write(self, record: dict) -> None:
        atomic_write(self._path(record["id"]), json.dumps(record, indent=2) + "\n")

    async def _view(self, record: dict) -> dict:
        """The Mr shape, with the state and head read from the repo, which a person may have merged into."""
        tip = await self._tip(record["branch"])
        state = record["state"]
        # A branch still at the commit the base had when the MR opened holds nothing to merge, so it is not merged.
        if (
            state == "open"
            and tip
            and tip != record.get("base_sha")
            and await self._ok("merge-base", "--is-ancestor", tip, f"refs/heads/{record['base']}")
        ):
            state = "merged"
        return {
            "id": record["id"],
            "url": None,
            "branch": record["branch"],
            "base": record["base"],
            "title": record["title"],
            "state": state,
            "head_sha": tip or record.get("head_sha", ""),
        }

    async def open_mr(
        self, branch: str, base: str | None, title: str, body: str, ticket_id: str
    ) -> dict:
        if not valid_branch(branch):
            raise PortError(400, "branch is not a valid branch name")
        mr_id = branch.replace("/", "-")
        existing = self._path(mr_id)
        if existing.exists():
            record = self._read(mr_id)
            if record["branch"] != branch:
                raise PortError(
                    409, f"{branch} and {record['branch']} map to the same merge request id {mr_id}"
                )
            return await self._view(record)
        base = base or await self._default_branch()
        if not valid_branch(base):
            raise PortError(400, "base is not a valid branch name")
        tip = await self._tip(branch)
        if tip is None:
            raise PortError(404, f"the branch {branch} is not in the repo, push it first")
        base_sha = await self._tip(base)
        if base_sha is None:
            raise PortError(404, f"the base branch {base} is not in the repo")
        self.mrs.mkdir(exist_ok=True)
        record = {
            "id": mr_id,
            "ticket_id": ticket_id,
            "branch": branch,
            "base": base,
            "title": title,
            "body": body,
            "state": "open",
            "head_sha": tip,
            "base_sha": base_sha,
            "created_at": now(),
            "comments": [],
        }
        self._write(record)
        return await self._view(record)

    async def get_mr(self, mr_id: str) -> dict:
        return await self._view(self._read(mr_id))

    def comment_mr(self, mr_id: str, body: str, marker: str | None) -> dict:
        with self._lock:
            record = self._read(mr_id)
            comment_id = upsert_comment(record.setdefault("comments", []), body, marker)
            self._write(record)
        return {"comment_id": comment_id}

    async def get_digest(self, hint_paths: list[str]) -> dict:
        branch = await self._default_branch()
        listing = await self._git("ls-tree", "-r", "--name-only", "-z", f"refs/heads/{branch}")
        files = [p for p in listing.split("\0") if p and not SKIP.search(p)][:MAX_FILES]
        readme = next((p for p in files if "/" not in p and p.lower().startswith("readme")), None)

        async def text(path: str) -> str:
            try:
                out = await self._git("show", f"refs/heads/{branch}:{path}")
            except GitError:
                return ""
            return "" if "\0" in out else out[:MAX_TEXT]

        snippets = []
        for path in [p for p in hint_paths if p in files][:MAX_HINTS]:
            if content := await text(path):
                snippets.append({"path": path, "text": content})
        return {
            "default_branch": branch,
            "files": files,
            "readme": await text(readme) if readme else "",
            "snippets": snippets,
        }

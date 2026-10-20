import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


class PortError(Exception):
    """A failure the port contract can say: the HTTP status, and whether a retry could help."""

    def __init__(self, status: int, message: str, retry_after_s: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after_s = retry_after_s

    def body(self) -> dict:
        # 5xx is retryable, the rest is not, and a rate limit (a 429 with a wait) is retryable too.
        error = {
            "status": self.status,
            "retryable": self.status >= 500 or self.retry_after_s is not None,
            "message": self.message,
        }
        if self.retry_after_s is not None:
            error["retry_after_s"] = self.retry_after_s
        return {"error": error}


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write(path: Path, text: str) -> None:
    """Writes through a temporary file in the same directory and an atomic rename, so a reader never sees half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
        # mkstemp makes a private file, and a person who edits the file on the host has to keep reading it.
        os.chmod(tmp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def upsert_comment(comments: list, body: str, marker: str | None) -> str:
    """Adds a comment, or rewrites the one that carries the same marker, and returns its id."""
    if marker:
        for comment in comments:
            if comment.get("marker") == marker:
                comment["body"], comment["at"] = body, now()
                return str(comment["id"])
    numbers = [
        int(str(c["id"])[1:]) for c in comments if re.fullmatch(r"c\d+", str(c.get("id", "")))
    ]
    comment = {"id": f"c{max(numbers, default=0) + 1}", "body": body, "at": now()}
    if marker:
        comment["marker"] = marker
    comments.append(comment)
    return comment["id"]

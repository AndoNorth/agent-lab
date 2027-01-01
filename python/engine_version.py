"""The engine version, one rule for the python package, the web build and the stack images.

It is read from git tags and never committed: a release adds a vX.Y.Z tag and no commit.

    python3 python/engine_version.py     # 0.1.0 on a tag, 0.1.0+3.g1a2b3c4 after it, 0.0.0+g1a2b3c4 before any tag

An image has no .git, so the build passes SFCT_ENGINE_VERSION (scripts/stack.sh does) and that wins.
SemVer build metadata (+...) marks a build that is not a release; precedence ignores it.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

UNKNOWN = "0.0.0+unknown"
_DESCRIBE_RE = re.compile(r"^v(?P<tag>\d+\.\d+\.\d+)(?:-(?P<n>\d+)-g(?P<sha>[0-9a-f]+))?$")


def from_describe(described: str) -> str:
    """Map `git describe --tags --long --always` output to a version string."""
    m = _DESCRIBE_RE.match(described.strip())
    if m:
        return (
            m.group("tag")
            if not m.group("n") or m.group("n") == "0"
            else (f"{m.group('tag')}+{m.group('n')}.g{m.group('sha')}")
        )
    sha = described.strip()
    return f"0.0.0+g{sha}" if re.fullmatch(r"[0-9a-f]{4,40}", sha) else UNKNOWN


def engine_version(repo: Path | None = None) -> str:
    """SFCT_ENGINE_VERSION if set, else git describe in `repo`, else UNKNOWN (no git or no checkout)."""
    if given := os.environ.get("SFCT_ENGINE_VERSION", "").strip().removeprefix("v"):
        return given
    cwd = repo or Path(__file__).resolve().parent
    try:
        out = subprocess.run(
            ["git", "describe", "--tags", "--long", "--always", "--match", "v[0-9]*"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    return from_describe(out.stdout) if out.returncode == 0 and out.stdout.strip() else UNKNOWN


if __name__ == "__main__":
    print(engine_version())

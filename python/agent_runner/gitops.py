import asyncio
import os
from dataclasses import dataclass
from pathlib import Path


class GitError(Exception):
    def __init__(self, message: str, *, auth: bool = False) -> None:
        super().__init__(message)
        self.auth = auth


@dataclass(frozen=True)
class Credentials:
    username: str
    token: str


# A rejected credential is never worth retrying.
_AUTH_MARKERS = (
    "authentication failed",
    "invalid username or password",
    "could not read username",
    "permission denied",
    "remote: invalid credentials",
    "requested url returned error: 401",
    "requested url returned error: 403",
    "bad credentials",
)

# git reads no user or system configuration and runs no hook, so nothing in a directory can change what the runner does.
_BASE_CONFIG = ["-c", "core.hooksPath=/dev/null", "-c", "advice.detachedHead=false"]
# The only config file git reads. It sets `safe.directory`, which git honours from a file but ignores on the command line.
_GITCONFIG = "/etc/runner-gitconfig"
_HELPER = '!f() { echo "username=$AIATM_GIT_USERNAME"; echo "password=$AIATM_GIT_TOKEN"; }; f'


def _env(creds: Credentials | None) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C",
        "HOME": "/nonexistent",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": _GITCONFIG if os.path.exists(_GITCONFIG) else "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/false",
    }
    if creds:
        env["AIATM_GIT_USERNAME"], env["AIATM_GIT_TOKEN"] = creds.username, creds.token
    return env


def redact(text: str, creds: Credentials | None) -> str:
    return text.replace(creds.token, "***") if creds and creds.token else text


async def git(
    args: list[str],
    cwd: Path | None = None,
    creds: Credentials | None = None,
    input_text: str | None = None,
) -> str:
    """Runs one git command with a clean environment and returns its stdout.

    The token reaches git only through an inline credential helper for this one command, so it is
    written to no config file, and never appears in the arguments.
    """
    cmd = ["git", *_BASE_CONFIG]
    if creds:
        cmd += ["-c", "credential.helper=", "-c", f"credential.helper={_HELPER}"]
    cmd += args
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        env=_env(creds),
        stdin=asyncio.subprocess.PIPE if input_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await proc.communicate(input_text.encode() if input_text is not None else None)
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode != 0:
        message = redact(
            err.decode(errors="replace").strip() or out.decode(errors="replace").strip(), creds
        )
        raise GitError(
            message or f"git {args[0]} failed",
            auth=any(m in message.lower() for m in _AUTH_MARKERS),
        )
    return out.decode(errors="replace")

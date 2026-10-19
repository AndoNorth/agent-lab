"""The only way this service reaches JIRA: `acli`, restricted to an allowlist of read commands.

Read-only is enforced here and nowhere else can bypass it: `AcliRunner.run` is the one place in the package
that starts a process, and it refuses any argument vector that is not one of the commands in `ALLOWED`.
The check is an allowlist, not a denylist, so a command that acli adds later is refused until someone
reads it and adds it here. A write cannot be issued by a configuration mistake, because no setting reaches
this table.
"""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

KEY = re.compile(r"[A-Z][A-Z0-9_]*-[1-9][0-9]{0,9}")
# Field ids and names acli accepts for --fields: words, commas and the `-field` exclusion form.
FIELDS = re.compile(r"[A-Za-z0-9_,.*-]{1,300}")
LIMIT = re.compile(r"[1-9][0-9]{0,3}")
# A JQL string is data in one argv element and never passes through a shell, so it only has to be bounded.
JQL = re.compile(r"[^\x00]{1,4000}", re.DOTALL)


class ReadOnlyViolation(Exception):
    """The argument vector is not an allowed read command, so nothing was started."""


class AcliError(Exception):
    """acli ran and failed, or could not run. `kind` says how, so the caller can pick the status to answer."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True)
class Command:
    path: tuple[str, ...]
    positionals: tuple[re.Pattern, ...]
    # A flag and the pattern its value must match in full, or None for a flag that takes no value.
    flags: dict[str, re.Pattern | None]


ALLOWED: tuple[Command, ...] = (
    Command(
        path=("jira", "workitem", "view"),
        positionals=(KEY,),
        flags={"--json": None, "--fields": FIELDS},
    ),
    Command(
        path=("jira", "workitem", "search"),
        positionals=(),
        flags={"--json": None, "--jql": JQL, "--limit": LIMIT, "--fields": FIELDS},
    ),
)


def check_read_only(argv: tuple[str, ...]) -> None:
    """Raises ReadOnlyViolation unless `argv` (without the binary) is exactly one of the allowed read commands."""
    command = next((c for c in ALLOWED if argv[: len(c.path)] == c.path), None)
    if command is None:
        raise ReadOnlyViolation(f"acli {' '.join(argv[:3])} is not an allowed read command")
    rest = list(argv[len(command.path) :])
    positionals: list[str] = []
    seen: set[str] = set()
    while rest:
        token = rest.pop(0)
        if token not in command.flags:
            if token.startswith("-"):
                raise ReadOnlyViolation(f"acli flag {token[:40]} is not allowed here")
            positionals.append(token)
            continue
        if token in seen:
            raise ReadOnlyViolation(f"acli flag {token} is given twice")
        seen.add(token)
        pattern = command.flags[token]
        if pattern is None:
            continue
        if not rest or not pattern.fullmatch(rest.pop(0)):
            raise ReadOnlyViolation(f"acli flag {token} has a missing or invalid value")
    if len(positionals) != len(command.positionals) or not all(
        p.fullmatch(v) for p, v in zip(command.positionals, positionals, strict=True)
    ):
        raise ReadOnlyViolation("acli arguments are missing or invalid")


def classify(text: str) -> str:
    """The failure kind of an acli message. The wording is acli's and JIRA's, so this is a best-effort reading."""
    low = text.lower()
    if "rate limit" in low or "429" in low or "too many requests" in low:
        return "rate_limit"
    if "not found" in low or "does not exist" in low or "404" in low:
        return "not_found"
    if any(w in low for w in ("unauthorized", "forbidden", "401", "403", "not logged in", "login")):
        return "auth"
    return "unavailable"


class AcliRunner:
    """Runs allowed acli commands and returns their output. The login is a copy of the owner's, kept private to this process."""

    def __init__(
        self,
        binary: str = "acli",
        *,
        login_dir: Path | None = None,
        home: Path | None = None,
        timeout_s: float = 25.0,
    ) -> None:
        self._binary = binary
        self._timeout_s = timeout_s
        self._env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
        # The fake acli of the mock profile reads its own settings, nothing else crosses.
        self._env.update({k: v for k, v in os.environ.items() if k.startswith("AIATM_FAKE_ACLI_")})
        if home is not None:
            self._env["HOME"] = str(home)
            if login_dir is not None:
                self._copy_login(login_dir, home)

    @staticmethod
    def _copy_login(login_dir: Path, home: Path) -> None:
        """acli may want to write beside its login, which is mounted read-only, so it works on a private copy."""
        target = home / ".config" / "acli"
        if not login_dir.is_dir():
            raise AcliError(
                "auth", f"no acli login at {login_dir}: mount the owner's ~/.config/acli"
            )
        shutil.rmtree(target, ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copytree(login_dir, target)
        for path in [target, *target.rglob("*")]:
            path.chmod(0o700 if path.is_dir() else 0o600)

    def run(self, *argv: str) -> str:
        check_read_only(argv)
        try:
            done = subprocess.run(
                [self._binary, *argv],
                capture_output=True,
                text=True,
                timeout=self._timeout_s,
                env=self._env,
                stdin=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired as err:
            raise AcliError("timeout", f"acli did not answer in {self._timeout_s:g}s") from err
        except OSError as err:
            raise AcliError("unavailable", f"cannot run acli: {err.strerror}") from err
        if done.returncode != 0:
            message = (done.stderr.strip() or done.stdout.strip() or f"exit {done.returncode}")[
                :300
            ]
            raise AcliError(classify(message), message)
        return done.stdout

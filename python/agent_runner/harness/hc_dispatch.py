"""Runs one step as a headless Claude Code session in a per-run sandbox on the lab host, through `hc`.

The sandbox is a git worktree of a template workspace, in the dispatching user's own home. The job's workspace is
copied into it, the run token is staged as a 0600 file on tmpfs (over stdin, never argv) and read into the session
environment as it starts, and the changed files are copied back over the job workspace. Claude Code keeps its own state
for the session in the sandbox too (SESSION_STATE). The sandbox, the staged files and the `hc` session are removed on
success, failure, timeout and cancel.

Limits: files the agent deletes in the sandbox are not deleted in the job workspace, and the agent runs as the lab
user (the sandbox is a directory, not a jail). Its Read, Glob and Grep are refused only /proc, the runtime folder where
the tokens are staged, the credential stores and the sessions' Claude Code state in DENIED_READS, so the rest of that
user's home, other runs' sandboxes included, stays readable. Its Edit and Write reach only the sandbox's work/project
(EDIT_RULE), but a command on the workspace's Bash allow list can write wherever the lab user can, and `git commit`
adds to the template repository's objects, which the sandbox's worktree shares. A Bash command runs in Claude Code's
own bubblewrap sandbox (SCRUB), which keeps the run token from it but not those writes.
"""

import asyncio
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import shlex
import tarfile
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Protocol

from agent_runner.harness import AdapterInput, AdapterOutput, HarnessUnavailable
from agent_runner.harness.claude_code import (
    READ_ONLY_TOOLS,
    TEST_COMMAND,
    TEST_RULES,
    _Stream,
    build_prompt,
)
from agent_runner.models import Failure, Usage
from agent_runner.workspace import chown_tree

log = logging.getLogger("agent_runner.hc_dispatch")

TOOLS = "Read,Glob,Grep,Edit,Write"
# The only files a session's Edit and Write may change are under work/project, the folder copied back over the job
# workspace. A bare Edit or Write approval would let them change any file the lab user can write, such as other runs'
# sandboxes, the template workspace the next run is cut from and the sandbox's own AGENTS.md, and dontAsk refuses an
# edit no rule approves. Claude Code applies an Edit rule to Write too, and takes a `./` path from the shell's current
# folder, which is the sandbox root as long as no Bash command changes it (KEEP_CWD), so the rule needs no host path.
EDIT_RULE = "Edit(./work/project/**)"
FILE_EDIT_TOOLS = ("Edit", "Write")
# Each job's sandbox is a folder of this one, under the lab user's home.
SANDBOX_ROOT = ".lab/worktrees"
# Left to itself, claude 2.1.301 writes ~/.claude.json and ~/.claude (backups of that file, the account's synced policy
# and settings, project memory and a folder per session) and /tmp/claude-<uid>. On a lab host those outlive the run,
# pile up and are read by the sessions of later runs. CLAUDE_CONFIG_DIR and CLAUDE_CODE_TMPDIR point them at this
# folder of the sandbox instead, which goes with the sandbox, except its temp folder (see SESSION_TMP). Claude Code still makes $XDG_RUNTIME_DIR/cc-socks, one
# folder shared by every session of the user that its own socket leaves empty on exit; moving it would mean changing
# XDG_RUNTIME_DIR, where programs the session runs through Bash look for their own sockets.
SESSION_STATE = ".claude-session"
# Claude Code's temp folder holds its bubblewrap bridge sockets, and a unix socket path is cut at 107 bytes. Under the
# sandbox the path (home, `.lab/worktrees/<run_id>/<step>-<n>-<attempt>/.claude-session/tmp/claude-<uid>/...`) is
# longer than that once a run id names the folder, and every Bash command then fails to start. It lives instead in a
# folder named for the session under the lab user's temp folder, which cleanup removes.
SESSION_TMP = "${TMPDIR:-/tmp}"
# Where a session could read a credential from: every process environment under /proc (its own holds the run token), the
# lab user's runtime folder and the credential stores in the lab user's home. The sandbox is under that home too, and
# Claude Code puts a deny rule above any allow rule, so denying the whole home folder would refuse the session its own
# files. Claude Code applies Read rules to Glob and Grep as well. Every session's Claude Code state is refused as well,
# as it was while it lived in ~/.claude.
DENIED_READS = ",".join(
    f"Read({path})"
    for path in (
        "//proc/**",
        # Every job's token and prompt wait in this folder until that job's session starts, so a session running
        # beside another job could read that job's token here. The session's shell fills in the folder's path, whose
        # own leading `/` makes the `//` that starts an absolute rule.
        "/$XDG_RUNTIME_DIR/**",
        "~/.ssh/**",
        "~/.gnupg/**",
        "~/.claude/**",
        "~/.claude.json",
        # Another session's temp folder (`$TB` is the lab user's temp folder, set before the session starts): its name is the session's, `sfct-<run hex>-<step>-<n>-<attempt>`.
        "/$TB/sfct-*/**",
        # Two folders down: the run's folder, then the job's.
        f"~/{SANDBOX_ROOT}/*/*/{SESSION_STATE}/**",
        "~/.config/**",
        "~/.local/**",
        "~/.netrc",
        "~/.git-credentials",
        "~/.aws/**",
        "~/.azure/**",
        "~/.kube/**",
        "~/.docker/**",
        "~/.npmrc",
        "~/.pypirc",
        "~/.*_history",
    )
)
# Claude Code ignores the permissions.allow list of a project nobody accepted its trust dialog for, which a fresh sandbox
# never has, so a session that gets Bash is handed the workspace's own list as --allowedTools, and the dontAsk mode
# refuses every command that needs approval and is not on it (acceptEdits would also approve touch, mkdir, cp, mv and
# rm). Commands Claude Code counts as read-only, such as ls, cat and grep, still run without approval, but only inside
# the working directory and under DENIED_READS.
BASH_TOOL = "Bash"
# A command the session runs, such as a test the agent wrote, could read the run token from the environment of claude
# and of the `timeout` around it under /proc. With this set, claude 2.1.301 runs each Bash command in a bubblewrap sandbox
# with its own PID namespace and no credentials in its environment, and refuses to start where bubblewrap is missing.
# The sandbox also needs socat and unprivileged user namespaces. Without either every Bash command fails, and the token
# stays unreadable.
# claude then also overrides --permission-mode dontAsk with its default mode, which in a -p session refuses the same
# unapproved calls.
SCRUB = "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1"
# After a Bash command that changes the shell's folder, such as the `cd work/project` of the test command the prompt
# names, EDIT_RULE's `./` path no longer reaches work/project, and claude 2.1.301 refuses every later Edit and Write of
# the session ("Claude requested permissions to write to ..."). With this set, the shell goes back to the sandbox root
# after each command.
KEEP_CWD = "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1"
WORKSPACE_SETTINGS = ".claude/settings.json"
# An allow entry is a tool name with an optional specifier in brackets. Anything else, a leading dash above all, would
# reach claude's command line as a flag of its own.
_ALLOW_RULE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*(\(.*\))?")
# What a target's verify command may hold to become an allow rule: words, paths and flags. A pipe, redirect, quote or
# substitution would make the rule mean more than its text, so a command with one is refused, not approved.
_VERIFY_WORDS = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/=:@+,-]*")
STEP_TIMEOUT_S = 60.0
# Copying the workspace in and out moves a whole tree, so it is not held to the short step limit.
COPY_TIMEOUT_S = 600.0
# `hc exec` refuses more than 8 MiB on stdin and cuts its output at 8 MiB without an error, so a workspace moves in
# pieces well under that and is checked by size and checksum at the end. This needs nothing but `hc exec`, so it holds
# on every deployment, whatever way the machine was paired.
CHUNK = 4 * 1024 * 1024
HC_EXEC_MAX_TIMEOUT_S = 600
CLEANUP_STEP_TIMEOUT_S = 30.0
POLL_S = 1.0
WAIT_S = 30
# The agent's own wall clock is cut a little short of the runner's, so a timeout is reported by this harness
# (and the session interrupted) before the runner cancels it.
DEADLINE_MARGIN_S = 10.0
ERROR_TAIL = 500
EFFORTS = ("low", "medium", "high", "xhigh", "max")
_MODEL = re.compile(r"[A-Za-z0-9._:/][A-Za-z0-9._:/-]{0,63}")
# A session that is gone and wrote no exit code for this many checks in a row is dead, not slow.
DEAD_CHECKS = 2
LOCK_WAIT_S = 120
# A run's first job builds the workspace and pins the commit it cut its sandbox from in a file named for the run, in
# this folder of the workspace's git directory. The run's later jobs cut from that commit, so a build at another run's
# start never changes a run between its steps.
PINS_DIR = "sfct-runs"
# A run's pin is deleted this many days after its first job. A run still waiting at a gate after that gets a fresh
# build at its next job.
PIN_KEEP_DAYS = 30
# The run id names the run's pin file, so it is held to a file name alphabet with no leading dot.
_RUN_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}")
# `<run_id>-<step>-<n>`, the job id the workflow builds. The step is split off by the run id the job carries.
_JOB_ID = re.compile(r"(?P<run>[A-Za-z0-9_-][A-Za-z0-9._-]{0,127})-(?P<step>[a-z_]+)-(?P<n>\d+)")
NO_TOKEN_EXIT = 97
# What GNU `timeout` exits with when it ends the command at its deadline.
TIMEOUT_EXIT = 124
NO_NIX_EXIT = 96
# The workspace sets KUBECONFIG and GIT_CONFIG_GLOBAL in `.claude/settings.json`, which only a Claude session applies.
# The preflight runs outside one, so it exports the same names first and checks the environment the agent will have.
SETTINGS_ENV = (
    "eval \"$(python3 -c 'import json,re,shlex;"
    'e=json.load(open(".claude/settings.json")).get("env",{});'
    'print("".join("export %s=%s;" % (k,shlex.quote(str(v))) for k,v in e.items() if re.fullmatch("[A-Za-z_][A-Za-z0-9_]*",k)))'
    "' 2>/dev/null)\" || true; "
)


# What a session's own verify commands build inside the workspace: `uv run` makes .venv with a lib64 symlink, which the
# workspace mirror refuses, and none of it is part of the change. Matched at any depth, as tar does.
PULL_EXCLUDES = (".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache")


class HcRunner(Protocol):
    async def exec(self, args: list[str], stdin: bytes | None = None) -> tuple[int, bytes]:
        """Runs `hc <args>` and returns its exit code and output. Output holds stderr too on a non-zero exit."""
        ...


# `hc` gets only what it needs for its config directory and the SSH hop. The runner's own environment holds the git
# token and the integration key, which `hc` has no use for.
_HC_ENV_KEEP = (
    "PATH",
    "HOME",
    "SSH_AUTH_SOCK",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
)


def _hc_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in _HC_ENV_KEEP if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("HC_")})
    env["LANG"] = "C.UTF-8"
    return env


def _json_line(out: bytes) -> dict:
    """The first line of `hc` output that is a JSON object, or {} when there is none."""
    for line in out.decode(errors="replace").splitlines():
        if line.startswith("{"):
            try:
                parsed = json.loads(line)
            except ValueError:
                return {}
            return parsed if isinstance(parsed, dict) else {}
    return {}


def _has_machine(out: bytes, name: str) -> bool:
    machines = _json_line(out).get("machines")
    return isinstance(machines, list) and any(
        isinstance(m, dict) and m.get("name") == name for m in machines
    )


def _is_name_taken(out: bytes) -> bool:
    err = _json_line(out).get("error")
    return isinstance(err, dict) and err.get("kind") == "name_taken"


class _StepFailed(Exception):
    """A dispatch step failed. The message never holds the token, which only ever travels over stdin."""


class SubprocessHc:
    """The real `hc`. It pairs the machine over SSH on first use when a target is configured."""

    def __init__(self, machine: str, ssh_target: str = "", ssh_key: str = "") -> None:
        self._machine, self._target, self._key = machine, ssh_target, ssh_key
        self._paired: asyncio.Lock | bool = asyncio.Lock()

    async def _ensure_machine(self) -> None:
        if self._paired is True:
            return
        async with self._paired:  # type: ignore[union-attr]
            code, out = await self._run(["machine", "ls"])
            if code == 0 and _has_machine(out, self._machine):
                self._paired = True
                return
            if not self._target:
                if code != 0:
                    # `machine ls` itself failed, so the machine may well be paired: say what hc said, not "not paired".
                    raise _StepFailed(
                        f"hc machine ls failed (status {code}): {out.decode(errors='replace')[-ERROR_TAIL:]}"
                    )
                raise _StepFailed(
                    f"hc is not paired with {self._machine!r} and SFCT_HC_SSH_TARGET is not set"
                )
            via = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]
            if self._key:
                via += ["-o", "IdentitiesOnly=yes", "-i", self._key]
            via.append(self._target)
            code, out = await self._run(
                ["machine", "add", "--via", shlex.join(via), "--name", self._machine]
            )
            # name_taken means a concurrent job paired it first.
            if code != 0 and not _is_name_taken(out):
                raise _StepFailed(
                    f"hc machine add failed: {out.decode(errors='replace')[-ERROR_TAIL:]}"
                )
            self._paired = True

    async def exec(self, args: list[str], stdin: bytes | None = None) -> tuple[int, bytes]:
        await self._ensure_machine()
        return await self._run(args, stdin)

    @staticmethod
    async def _run(args: list[str], stdin: bytes | None = None) -> tuple[int, bytes]:
        proc = await asyncio.create_subprocess_exec(
            "hc",
            *args,
            env=_hc_env(),
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await proc.communicate(stdin)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        code = proc.returncode or 0
        return code, out if code == 0 else out + err


def _failed(reason: str, message: str, **kwargs) -> AdapterOutput:
    return AdapterOutput("failed", failure=Failure(reason=reason, message=message), **kwargs)


_VERIFY_CD = re.compile(r"(?:cd (?P<dir>[A-Za-z0-9._@+-][A-Za-z0-9._@+/-]*) && )?(?P<run>.+)")


def session_verify(commands: tuple[str, ...], workdir: str = "") -> list[tuple[str, str]]:
    """The target's verify commands a session may run, as (command from the sandbox root, command to approve) pairs.

    A command is plain words, optionally after one `cd <dir> &&` that stays inside the repo: Claude Code refuses a command
    with a second `cd` ("Multiple directory changes in one command require approval"), so the `cd` is folded into the one
    that leaves the sandbox root, and the words after it are what a `Bash(<words>:*)` rule approves. One that is anything
    else fails the job before a session starts. With a `workdir`, only the commands whose folder is it, inside it or above
    it remain, because the rest of the repo is not in the session's workspace.
    """
    scope = workdir.strip("/")
    scope = "" if scope == "." else scope
    kept: list[tuple[str, str]] = []
    for command in commands:
        m = _VERIFY_CD.fullmatch(command)
        folder = (m.group("dir") or "").strip("/") if m else ""
        folder = "" if folder == "." else folder
        if (
            not m
            or ".." in folder.split("/")
            or m.group("run").startswith("cd ")
            or m.group("run") == "cd"
            or not _VERIFY_WORDS.fullmatch(m.group("run"))
        ):
            raise _StepFailed(
                f"the target's verify command {command!r} cannot be approved for a session: "
                "it must be plain words, optionally after one `cd <dir> &&` that stays inside the repo"
            )
        inside = (
            not scope
            or not folder
            or folder == scope
            or folder.startswith(scope + "/")
            or scope.startswith(folder + "/")
        )
        if inside:
            at = f"work/project/{folder}" if folder else "work/project"
            kept.append((f"cd {at} && {m.group('run')}", m.group("run")))
    return kept


class HcDispatchHarness:
    # The runner asks this before a preflight job: only a harness that dispatches to a lab host has one to check.
    runs_preflight = True

    def __init__(
        self,
        runner: HcRunner,
        machine: str,
        template: str,
        bash: bool = False,
        nix: bool = False,
        source: str = "",
        layer: str = "",
    ) -> None:
        self._hc, self._machine, self._template = runner, machine, template
        self._bash = bash
        self._nix = nix
        # A checkout of this repository on the dispatch host. When set, each run's first job builds the workspace from
        # it with its scripts/build-workspace.sh, and `layer` names the layer (empty keeps the script's default).
        self._source, self._layer = source, layer
        self.poll_s = POLL_S

    # -- hc plumbing

    async def _rx(
        self, script: str, stdin: bytes | None = None, *, step: str, timeout: float | None = None
    ) -> bytes:
        args = ["exec", "--on", self._machine] + (["-i"] if stdin is not None else [])
        if timeout and timeout > STEP_TIMEOUT_S:
            # hc ends the program itself after 60s unless told otherwise, whatever this side waits for.
            args += ["--timeout", str(min(int(timeout), HC_EXEC_MAX_TIMEOUT_S))]
        code, out = await asyncio.wait_for(
            self._hc.exec([*args, "sh", "-c", script], stdin), timeout or STEP_TIMEOUT_S
        )
        if code != 0:
            raise _StepFailed(
                f"{step} failed ({code}): {out.decode(errors='replace')[-ERROR_TAIL:]}"
            )
        return out

    async def _push(self, data: bytes, dest: str, *, step: str) -> None:
        """Writes `data` to `dest` on the host in pieces, then checks the host's copy against its checksum."""
        target = shlex.quote(dest)
        pieces = [data[i : i + CHUNK] for i in range(0, len(data), CHUNK)] or [b""]
        for n, piece in enumerate(pieces):
            await self._rx(
                f"umask 077; cat {'>>' if n else '>'} {target}",
                piece,
                step=f"{step} (part {n + 1} of {len(pieces)})",
                timeout=COPY_TIMEOUT_S,
            )
        out = await self._rx(
            f"sha256sum < {target}", step=f"{step} (check)", timeout=COPY_TIMEOUT_S
        )
        if out.decode(errors="replace").split()[:1] != [hashlib.sha256(data).hexdigest()]:
            raise _StepFailed(f"{step} failed: the copy on the host does not match what was sent")

    async def _pull(self, src: str, archive: str, *, step: str) -> bytes:
        """Packs `src` on the host into `archive`, reads it back in pieces and checks size and checksum. A short or
        altered read is an error, because a truncated archive must never be unpacked over the job workspace."""
        a = shlex.quote(archive)
        excludes = " ".join(f"--exclude={shlex.quote(name)}" for name in PULL_EXCLUDES)
        meta = await self._rx(
            f"cd {shlex.quote(src)} && tar czf {a} {excludes} . && sha256sum < {a} && wc -c < {a}",
            step=f"{step} (pack)",
            timeout=COPY_TIMEOUT_S,
        )
        fields = meta.decode(errors="replace").split()
        try:
            digest, size = fields[0], int(fields[-1])
        except (IndexError, ValueError):
            raise _StepFailed(f"{step} failed: the host did not report the archive size") from None
        count = max(-(-size // CHUNK), 1)
        parts = [
            await self._rx(
                f"tail -c +{n * CHUNK + 1} {a} | head -c {CHUNK}",
                step=f"{step} (part {n + 1} of {count})",
                timeout=COPY_TIMEOUT_S,
            )
            for n in range(count)
        ]
        data = b"".join(parts)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise _StepFailed(f"{step} failed: the archive was cut short or changed in transit")
        return data

    async def _workspace_allow(self, d: str) -> list[str]:
        """The permissions.allow entries of the sandbox's `.claude/settings.json`, none when it has no such file."""
        out = await self._rx(
            f"cat {d}/{WORKSPACE_SETTINGS} 2>/dev/null || true",
            step="read the workspace allow list",
        )
        if not out.strip():
            return []
        try:
            settings = json.loads(out)
        except ValueError:
            raise _StepFailed(f"the workspace's {WORKSPACE_SETTINGS} is not valid JSON") from None
        permissions = settings.get("permissions") if isinstance(settings, dict) else None
        allow = permissions.get("allow", []) if isinstance(permissions, dict) else []
        if not isinstance(allow, list):
            raise _StepFailed(
                f"permissions.allow in the workspace's {WORKSPACE_SETTINGS} is not a list"
            )
        for rule in allow:
            if not isinstance(rule, str) or not _ALLOW_RULE.fullmatch(rule):
                raise _StepFailed(
                    f"the workspace's {WORKSPACE_SETTINGS} allows {rule!r}, which is not a permission rule"
                )
            # A bare Write or an Edit rule beside EDIT_RULE would approve edits outside work/project again.
            if rule.split("(", 1)[0] in FILE_EDIT_TOOLS:
                raise _StepFailed(
                    f"the workspace's {WORKSPACE_SETTINGS} allows {rule!r}, but a dispatched session may edit "
                    "files only under work/project"
                )
        return allow

    async def _hc_call(self, *args: str, step: str) -> bytes:
        code, out = await asyncio.wait_for(self._hc.exec(list(args)), STEP_TIMEOUT_S)
        if code != 0:
            raise _StepFailed(
                f"{step} failed ({code}): {out.decode(errors='replace')[-ERROR_TAIL:]}"
            )
        return out

    # -- the run

    async def run(self, inp: AdapterInput) -> AdapterOutput:
        if not inp.run_token and not inp.task.preflight:
            return _failed("harness_error", "the hc dispatch harness needs a per-run Claude token")
        if inp.claude_model and not _MODEL.fullmatch(inp.claude_model):
            return _failed("harness_error", "the Claude model name is not a valid model id")
        if inp.claude_effort and inp.claude_effort not in EFFORTS:
            return _failed(
                "harness_error", "the reasoning effort is not one of " + ", ".join(EFFORTS)
            )
        job = _JOB_ID.fullmatch(inp.job_id)
        if not _RUN_ID.fullmatch(inp.run_id) or not job or job["run"] != inp.run_id:
            return _failed(
                "harness_error",
                "naming the sandbox needs a valid run id and a job id of that run (<run_id>-<step>-<n>)",
            )
        started = asyncio.get_running_loop().time()
        # The attempt suffix keeps a retried job's names apart from what a lost or half-cleaned attempt left.
        attempt = uuid.uuid4().hex[:4]
        sandbox = _Sandbox(
            f"sfct-{inp.job_id}-{attempt}",
            inp.run_id,
            f"{job['step']}-{job['n']}-{attempt}",
            _session_name(inp.run_id, job["step"], job["n"], attempt),
        )
        try:
            out = await self._dispatch(inp, sandbox, started)
        except _StepFailed as err:
            out = _failed("harness_error", str(err))
        except tarfile.TarError as err:
            out = _failed("harness_error", f"the sandbox returned an unusable archive: {err}")
        except TimeoutError:
            out = _failed("harness_error", "an hc call did not answer in time")
        finally:
            await self._cleanup(sandbox)
        return replace(out, workspace=sandbox.build)

    async def _dispatch(self, inp: AdapterInput, sb: "_Sandbox", started: float) -> AdapterOutput:
        base = (
            (await self._rx(f"echo $HOME/{SANDBOX_ROOT}", step="locate the sandbox root"))
            .decode()
            .strip()
        )
        sb.run_dir = f"{base}/{sb.run_id}"
        sb.dir = f"{sb.run_dir}/{sb.folder}"
        d, ws, n = shlex.quote(sb.dir), shlex.quote(self._template), sb.name
        g = "git -c user.name=lab -c user.email=lab@localhost"
        # Jobs share the template repo, so the snapshot and worktree add run one at a time. A commit is made only
        # when something is staged, so a commit that fails for another reason fails the step.
        git_dir = f"{self._template.rstrip('/')}/.git"
        lock = shlex.quote(f"{git_dir}/sfct-dispatch.lock")
        snapshot = f"{g} add -A; if ! {g} diff --cached --quiet; then {g} commit -q -m 'dispatch snapshot'; fi; "
        if self._source:
            # The build, the snapshot, the run's pin and the worktree add all hold the one lock, so no other job
            # cuts a sandbox from a half-built copy or moves the copy between this run's build and its sandbox. The
            # build script uses the lock it finds open on fd 9 instead of taking it again.
            pins = f"{git_dir}/{PINS_DIR}"
            pin = shlex.quote(f"{pins}/{inp.run_id}")
            script = shlex.quote(f"{self._source.rstrip('/')}/scripts/build-workspace.sh")
            layer = f" --layer {shlex.quote(self._layer)}" if self._layer else ""
            # The lock file is in the workspace's git folder, so the first build's folder must exist before the lock.
            prepare = f"mkdir -p {ws}; [ -e {shlex.quote(git_dir)} ] || git -C {ws} init -q; "
            cut = (
                f"if [ ! -s {pin} ]; then "
                f"find {shlex.quote(pins)} -type f -mtime +{PIN_KEEP_DAYS} -delete 2>/dev/null || true; "
                f"{script} {ws} --repo {shlex.quote(self._source)}{layer}; {snapshot}"
                f"mkdir -p {shlex.quote(pins)}; git rev-parse HEAD > {pin}; fi; "
                f'{g} worktree add -q -b run/{sb.branch} {d} "$(cat {pin})"'
            )
            # The lock wait and the build both fall inside this one call.
            timeout: float | None = LOCK_WAIT_S + STEP_TIMEOUT_S
        else:
            prepare, cut, timeout = (
                "",
                f"{snapshot}{g} worktree add -q -b run/{sb.branch} {d}",
                None,
            )
        await self._rx(
            f"set -e; mkdir -p {shlex.quote(sb.run_dir)}; {prepare}cd {ws}; "
            f"( flock -w {LOCK_WAIT_S} 9 || {{ echo 'template repo lock busy' >&2; exit 1; }}; set -e; "
            f"{cut} ) 9>{lock}; mkdir -p {d}/work/project",
            step="create the sandbox",
            timeout=timeout,
        )
        # A copy cut from a build holds the file the build committed. A hand-edited copy has none, and its runs have no project.
        raw = await self._rx(
            f"cat {d}/.workspace-build.json 2>/dev/null || true", step="read the workspace build"
        )
        sb.build = _build(raw)
        if inp.task.preflight:
            return await self._preflight(inp, sb, started)
        archive = await asyncio.to_thread(_pack, inp.workspace)
        incoming = f"{sb.dir}/.transfer-in.tgz"
        await self._push(archive, incoming, step="copy the workspace in")
        await self._rx(
            f"cd {d}/work/project && tar xzf {shlex.quote(incoming)} && rm -f {shlex.quote(incoming)}",
            step="unpack the workspace",
            timeout=COPY_TIMEOUT_S,
        )

        tools = READ_ONLY_TOOLS if inp.task.read_only else TOOLS
        bash = self._bash and not inp.task.read_only
        rules = [READ_ONLY_TOOLS] if inp.task.read_only else [READ_ONLY_TOOLS, EDIT_RULE]
        if inp.task.read_only and inp.task.out_dir:
            # The session's files come back with the rest of work/project, so Write reaches only that folder.
            tools += ",Write"
            rules.append(f"Edit(./work/project/{inp.task.out_dir}/**)")
        available = f"{tools},{BASH_TOOL}" if bash else tools
        if bash:
            # The prompt names the target's verify commands, or else TEST_COMMAND, so their rules are approved whatever the
            # workspace's list holds.
            rules += [
                *(
                    [f"Bash({run}:*)" for _, run in session_verify(inp.verify, inp.workdir)]
                    if inp.verify
                    else TEST_RULES
                ),
                *await self._workspace_allow(d),
            ]
        approved = shlex.join(rules)

        prompt = _prompt(inp, can_run_tests=bash)
        await self._rx(
            f'umask 077; cat > "$XDG_RUNTIME_DIR/{n}.prompt"',
            prompt.encode(),
            step="stage the prompt",
        )
        await self._rx(
            f'umask 077; cat > "$XDG_RUNTIME_DIR/{n}.tok"',
            inp.run_token.encode(),
            step="stage the token",
        )

        model = f"--model {shlex.quote(inp.claude_model)} " if inp.claude_model else ""
        if inp.claude_effort:
            model += f"--effort {inp.claude_effort} "
        if inp.limits.max_turns:
            model += f"--max-turns {int(inp.limits.max_turns)} "
        deadline = max(
            inp.limits.timeout_s - min(DEADLINE_MARGIN_S, inp.limits.timeout_s * 0.1), 0.1
        )
        # With nix on and a flake.nix in the workspace, `claude` runs inside the flake's dev shell for this step's
        # profile, so the session has the tools the workspace declares. A workspace without a flake is left alone,
        # and a flake on a core without nix fails the step instead of quietly using the host's tools.
        nix_profile = "observer" if inp.task.read_only else "worker"
        nix_step = (
            "NIX=; if [ -f flake.nix ]; then "
            f'command -v nix >/dev/null || {{ echo "nix not found" >&2; echo {NO_NIX_EXIT} > exitcode; exit {NO_NIX_EXIT}; }}; '
            f'NIX="nix develop path:$PWD#{nix_profile} --command"; fi; '
            if self._nix
            else ""
        )
        # The lab user's own ~/.claude settings, MCP servers and login must not shape or pay for the session: only
        # project and local settings load, the token is required (never a fallback to the user's login), and the
        # lab-side `timeout` ends a session the runner can no longer reach.
        # With SCRUB, claude makes its sandbox's sockets and a claude-<uid> folder under TMPDIR rather than
        # CLAUDE_CODE_TMPDIR, so TMPDIR points at the session's own temp folder too (`$C`, see SESSION_TMP), and so
        # does the tests' own temp folder. It also
        # leaves empty files and folders in the lab user's home for the credential stores its sandbox masks.
        bash_env = f'export {SCRUB} {KEEP_CWD} TMPDIR="$C"; ' if bash else ""
        session = (
            f'T="$XDG_RUNTIME_DIR/{n}.tok"; P="$XDG_RUNTIME_DIR/{n}.prompt"; echo $$ > pid; '
            f'[ -s "$T" ] || {{ echo "no staged token" >&2; echo {NO_TOKEN_EXIT} > exitcode; exit {NO_TOKEN_EXIT}; }}; '
            'CLAUDE_CODE_OAUTH_TOKEN=$(cat "$T"); rm -f "$T"; export CLAUDE_CODE_OAUTH_TOKEN; '
            "unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; "
            f'S="$PWD/{SESSION_STATE}"; TB="{SESSION_TMP}"; C="$TB/{n}"; '
            # The temp folder is in a folder other local users can write to, and its name is in `ps`: a plain mkdir
            # refuses a folder someone made first, where `mkdir -p` would accept it.
            f'(umask 077; mkdir -p "$S/config" && mkdir "$C") || {{ echo "the session temp folder could not be created" >&2; echo 1 > exitcode; exit 1; }}; '
            'export CLAUDE_CONFIG_DIR="$S/config" CLAUDE_CODE_TMPDIR="$C"; '
            f"{bash_env}"
            f"{nix_step}"
            f"{'$NIX ' if self._nix else ''}timeout {max(int(deadline), 1)}s claude -p {model}--tools {available} --allowedTools {approved} "
            f'--disallowedTools "{DENIED_READS}" '
            "--permission-mode dontAsk --setting-sources project,local --strict-mcp-config "
            '--no-session-persistence --output-format stream-json --verbose < "$P" > events.jsonl 2> stderr; '
            'echo $? > exitcode; rm -f "$P"'
        )
        await self._hc_call(
            "run", "--on", self._machine, "--bg", "--name", n, "--cwd", sb.dir, "sh", "-c", _in_scope(sb.unit, session),
            step="start the session",
        )  # fmt: skip
        sb.started = True

        remaining = max(deadline - (asyncio.get_running_loop().time() - started), 0.1)
        try:
            died = await asyncio.wait_for(self._wait_done(n, d), remaining)
        except TimeoutError:
            await self._quiet(self._hc_call("interrupt", f"{self._machine}/{n}", step="interrupt"))
            return _failed(
                "timeout", f"the session did not finish within {inp.limits.timeout_s:g}s"
            )

        if died:
            tail = await self._rx(
                f"tail -c {ERROR_TAIL} {d}/stderr 2>/dev/null || true", step="read stderr"
            )
            message = tail.decode(errors="replace").strip()
            return _failed(
                "harness_error",
                "the session ended without a result" + (f": {message}" if message else ""),
                log_tail=message,
            )
        code = (await self._rx(f"cat {d}/exitcode", step="read the exit code")).decode().strip()
        if code == str(NO_TOKEN_EXIT):
            return _failed("harness_error", "the run token was not staged on the lab host")
        if code == str(TIMEOUT_EXIT):
            # The lab-side `timeout` ended the session first, which is the same outcome as the runner's own deadline.
            return _failed(
                "timeout", f"the session did not finish within {inp.limits.timeout_s:g}s"
            )
        raw = await self._rx(f"cat {d}/events.jsonl 2>/dev/null || true", step="read the result")
        result, reported = _replay(raw, inp)
        if code != "0" or result is None or result.get("is_error"):
            if result is None:
                tail = await self._rx(
                    f"tail -c {ERROR_TAIL} {d}/stderr 2>/dev/null || true", step="read stderr"
                )
                message = (
                    tail.decode(errors="replace").strip()
                    or f"claude exited with status {code} and no result"
                )
            else:
                message = (
                    result.get("result") or ""
                ).strip() or f"claude exited with status {code}"
            return _failed("harness_error", message, log_tail=message[-1500:])

        back = await self._pull(
            f"{sb.dir}/work/project", f"{sb.dir}/.transfer-out.tgz", step="copy the workspace back"
        )
        await asyncio.to_thread(_unpack, back, inp.workspace, inp.run_as)

        usage_raw = result.get("usage") or {}
        turns = result.get("num_turns") or 0
        summary = (result.get("result") or "").strip()
        return AdapterOutput(
            "done",
            summary or "The agent finished without a summary.",
            usage=Usage(
                input_tokens=usage_raw.get("input_tokens") or 0,
                output_tokens=usage_raw.get("output_tokens") or 0,
                cache_read_tokens=usage_raw.get("cache_read_input_tokens") or 0,
                cache_creation_tokens=usage_raw.get("cache_creation_input_tokens") or 0,
                requests=turns,
                # The id the session reports, not the alias it was asked for: the binary decides what an alias means.
                model=reported or inp.claude_model or "claude",
                effort=inp.claude_effort or "",
            ),
            log_tail=summary[-1500:],
            turns=turns,
            permission_denials=result["permission_denials"]
            if isinstance(result.get("permission_denials"), list)
            else None,
        )

    async def _preflight(self, inp: AdapterInput, sb: "_Sandbox", started: float) -> AdapterOutput:
        """Runs the workspace's `.claude/preflight.sh` in the sandbox, started like the session so it sees the same
        environment. Exit 0 passes, exit 1 is a failed check whose FAIL lines are the message, anything else is a fault."""
        n, d = sb.name, shlex.quote(sb.dir)
        deadline = max(inp.limits.timeout_s - min(DEADLINE_MARGIN_S, inp.limits.timeout_s * 0.1), 1)
        script = (
            f"echo $$ > pid; {SETTINGS_ENV}"
            f"[ -f .claude/preflight.sh ] || {{ echo 'no .claude/preflight.sh in the workspace' > out; echo 2 > exitcode; exit 2; }}; "
            f"timeout {int(deadline)}s bash .claude/preflight.sh worker > out 2>&1; echo $? > exitcode"
        )
        await self._hc_call(
            "run", "--on", self._machine, "--bg", "--name", n, "--cwd", sb.dir, "sh", "-c", _in_scope(sb.unit, script),
            step="start the preflight",
        )  # fmt: skip
        sb.started = True
        remaining = max(deadline - (asyncio.get_running_loop().time() - started), 0.1)
        try:
            died = await asyncio.wait_for(self._wait_done(n, d), remaining)
        except TimeoutError:
            await self._quiet(self._hc_call("interrupt", f"{self._machine}/{n}", step="interrupt"))
            return _failed(
                "timeout", f"the preflight did not finish within {inp.limits.timeout_s:g}s"
            )
        text = (
            await self._rx(f"cat {d}/out 2>/dev/null || true", step="read the preflight")
        ).decode(errors="replace")
        if died:
            # A launcher that failed (a scope systemd refused) leaves its message here, not in the script's `out`.
            tail = await self._rx(
                f"tail -c {ERROR_TAIL} {d}/stderr 2>/dev/null || true", step="read stderr"
            )
            message = tail.decode(errors="replace").strip()
            return _failed(
                "harness_error",
                "the preflight ended without a result" + (f": {message}" if message else ""),
                log_tail=text[-1500:],
            )
        code = (await self._rx(f"cat {d}/exitcode", step="read the exit code")).decode().strip()
        if code == "0":
            return AdapterOutput(
                "done", text.strip()[-1500:] or "PREFLIGHT OK", log_tail=text[-1500:]
            )
        if code == "1":
            lines = [x for x in text.splitlines() if x.startswith(("FAIL", "PREFLIGHT FAILED"))]
            message = "\n".join(lines) or text.strip()
            return _failed(
                "harness_error",
                "Preflight failed:\n" + message[-ERROR_TAIL * 3 :],
                log_tail=text[-1500:],
            )
        if code == str(TIMEOUT_EXIT):
            return _failed(
                "timeout", f"the preflight did not finish within {inp.limits.timeout_s:g}s"
            )
        return _failed(
            "harness_error",
            f"the preflight script exited with status {code}: {text.strip()[-ERROR_TAIL:]}",
            log_tail=text[-1500:],
        )

    async def _wait_done(self, name: str, d: str) -> bool:
        """Waits for the exit code file. True when the session died without writing one."""
        gone = 0
        while True:
            # `hc wait` exits non-zero when it only checks in, so its status says nothing about the run.
            await self._hc.exec(["wait", f"{self._machine}/{name}", "--timeout", str(WAIT_S)])
            code, out = await self._hc.exec(self._rx_args(f"cat {d}/exitcode 2>/dev/null"))
            if code == 0 and out.strip():
                return False
            probe, out = await self._hc.exec(self._rx_args(_probe(d)))
            # Only an explicit `dead` from the probe counts: a transport failure or a session not started yet is unknown.
            dead = probe == 0 and out.decode(errors="replace").strip() == "dead"
            gone = gone + 1 if dead else 0
            if gone >= DEAD_CHECKS:
                return True
            await asyncio.sleep(self.poll_s)

    def _rx_args(self, script: str) -> list[str]:
        return ["exec", "--on", self._machine, "sh", "-c", script]

    # -- cleanup

    @staticmethod
    async def _quiet(coro) -> None:
        try:
            await asyncio.wait_for(coro, CLEANUP_STEP_TIMEOUT_S)
        except Exception as err:  # cleanup is best effort and must not hide the real outcome
            log.warning("hc dispatch cleanup step failed: %s", err)

    async def _cleanup(self, sb: "_Sandbox") -> None:
        n, m = sb.name, self._machine
        if sb.started:
            await self._quiet(self._hc_call("kill", f"{m}/{n}", step="kill"))
            await self._quiet(self._hc_call("rm", f"{m}/{n}", step="rm"))
        ws = shlex.quote(self._template)
        # The staged files go first: they are the only thing of value in the sandbox.
        script = (
            f'cd "$XDG_RUNTIME_DIR" && rm -f {n}.tok {n}.prompt; rm -rf "{SESSION_TMP}/{n}"; '
            f"{f'git -C {ws} worktree remove --force {shlex.quote(sb.dir)} 2>/dev/null; rm -rf {shlex.quote(sb.dir)}; ' if sb.dir else ''}"
            # Only an empty run folder goes: another job of the run may still hold its own folder in it.
            f"{f'rmdir {shlex.quote(sb.run_dir)} 2>/dev/null; ' if sb.dir else ''}"
            f"git -C {ws} worktree prune 2>/dev/null; git -C {ws} branch -D run/{sb.branch} >/dev/null 2>&1; true"
        )
        await self._quiet(self._rx(script, step="clean up the sandbox"))


def _session_name(run_id: str, step: str, n: str, attempt: str) -> str:
    """The `hc` session name. `hc run --name` takes 1 to 32 characters of a-z 0-9 - _ ., and a run id's ticket key can
    hold capitals, so `sfct-<job_id>-<attempt>` is not always a valid name and is usually too long. The session carries
    the last 8 characters of the run id (its lowercase hex suffix) and the step is cut to fit. The full job id stays
    in the scope, the folder and the branch, which is where the sampler reads the run."""
    head, tail = f"sfct-{run_id[-8:]}-", f"-{n}-{attempt}"
    return head + step[: max(32 - len(head) - len(tail), 1)] + tail


class _Sandbox:
    def __init__(self, name: str, run_id: str, folder: str, session: str) -> None:
        # `unit` is `sfct-<job_id>-<attempt>`, the scope's name without `.scope`; `name` is the `hc` session.
        self.unit = name
        self.name = session
        self.run_id = run_id
        # The job's own folder under the run's, and the branch `<job_id>-<attempt>`.
        self.folder = folder
        self.branch = name.removeprefix("sfct-")
        self.run_dir = ""
        self.dir = ""
        self.started = False
        # `.workspace-build.json` read from the sandbox once it is cut, None when the copy holds none.
        self.build: dict | None = None


def _build(raw: bytes) -> dict | None:
    """The build file's content, or None when it is missing or not an object with a layer and a commit."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not data.get("layer") or not data.get("commit"):
        return None
    return data


def _in_scope(name: str, script: str) -> str:
    """Wraps a session's script so it runs in one transient scope named `<name>.scope` where the user has a service
    manager, which is what the sampler reads a run's CPU and memory from. Where there is none, the script runs as
    the terminal `hc` starts, which leads its own process group, and the pid it writes is that group's root.
    The wrapper writes the pid before the launcher runs, because `_probe` reads a missing pid file as a live session:
    a launcher that fails (a scope systemd refuses) would otherwise hold the job until its timeout. `systemd-run
    --scope` execs the script in the wrapper's own process, so the pid stays right, and the launcher's stderr goes to
    the sandbox's stderr file, which the harness reads when the session ends without a result.
    The script goes through a file, not the command line: `systemd-run` reads `$$` and `$VAR` in its arguments as its
    own substitutions, which would turn the script's `$$` into `$` and empty its variables."""
    return (
        f"J={shlex.quote(script)}; printf '%s\\n' \"$J\" > .session.sh; echo $$ > pid; "
        "if command -v systemd-run >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then "
        f"exec systemd-run --user --scope --quiet --collect --unit={name} sh .session.sh 2>> stderr; "
        "else exec sh .session.sh; fi"
    )


def _probe(d: str) -> str:
    """Prints `dead` only when the session's pid file exists and its process is gone, else `alive`."""
    pid = f"{d}/pid"
    return f'[ -f {pid} ] || {{ echo alive; exit 0; }}; if kill -0 "$(cat {pid})" 2>/dev/null; then echo alive; else echo dead; fi'


def _prompt(inp: AdapterInput, *, can_run_tests: bool = False) -> str:
    # The agent's cwd is the sandbox root and only ./work/project is copied back, so every instruction points there.
    # A target that lists verify commands has none for a workdir they all miss; that session is not given the fixed one instead.
    test_command = (
        f"cd work/project && {TEST_COMMAND}" if can_run_tests and not inp.verify else None
    )
    verify = tuple(c for c, _ in session_verify(inp.verify, inp.workdir)) if can_run_tests else ()
    body = build_prompt(inp, test_command=test_command, verify=verify).replace(
        "in the current directory", "in ./work/project"
    )
    scope = ""
    if inp.workdir:
        scope = (
            f"The task is scoped to ./work/project/{inp.workdir}. Only that directory, the files at the repo root and "
            "the files directly in the directories above it are present, so make changes inside it.\n"
        )
    if inp.context:
        listed = ", ".join(f"./work/project/{c}" for c in inp.context)
        scope += (
            f"Read these first when they exist, they hold the repo's own conventions: {listed}.\n"
        )
    return "Read and edit files under ./work/project only.\n" + scope + "\n" + body


def _replay(raw: bytes, inp: AdapterInput) -> tuple[dict | None, str]:
    """Feeds the session's event stream to the trace. Returns its final result event, if there was one, and the model id
    its init event names, or empty when that is missing or not a model id."""
    stream = _Stream(inp)
    for line in raw.splitlines():
        if line.strip():
            stream.feed(line)
    return stream.result, stream.model if _MODEL.fullmatch(stream.model) else ""


def _escapes(member: tarfile.TarInfo) -> bool:
    if not member.issym():
        return False
    target = posixpath.normpath(posixpath.join(posixpath.dirname(member.name), member.linkname))
    return posixpath.isabs(member.linkname) or target == ".." or target.startswith("../")


def _packable(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Leaves out `.git` and any symlink that points outside the workspace, which would let the agent reach the lab host."""
    if ".git" in Path(member.name).parts or _escapes(member):
        return None
    return member


def _pack(workspace: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        tf.add(workspace, arcname=".", filter=_packable)
    return buf.getvalue()


def _unpack(data: bytes, workspace: Path, run_as: tuple[int, int] | None) -> None:
    """Extracts what the sandbox sent. It is untrusted: the `data` filter refuses escapes, and `.git` is never touched."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for member in tf:
            if ".git" in Path(member.name).parts:
                continue
            if member.issym() or member.islnk():
                try:
                    tarfile.data_filter(member, str(workspace))
                except tarfile.FilterError:
                    continue
            tf.extract(member, workspace, filter="data")
    if run_as is not None:
        chown_tree(workspace, *run_as)


def factory() -> HcDispatchHarness:
    machine = os.environ.get("SFCT_HC_MACHINE", "")
    if not machine:
        raise HarnessUnavailable(
            "SFCT_HC_MACHINE is not set (the paired hc machine name the harness dispatches to)"
        )
    workspace = os.environ.get("SFCT_HC_WORKSPACE", "")
    if not workspace:
        raise HarnessUnavailable(
            "SFCT_HC_WORKSPACE is not set (the workspace path on the dispatch host)"
        )
    return HcDispatchHarness(
        SubprocessHc(
            machine,
            os.environ.get("SFCT_HC_SSH_TARGET", ""),
            os.environ.get("SFCT_HC_SSH_KEY", ""),
        ),
        machine,
        workspace,
        bash=os.environ.get("SFCT_HC_BASH", "0") == "1",
        nix=os.environ.get("SFCT_HC_NIX", "0") == "1",
        source=os.environ.get("SFCT_HC_WORKSPACE_SOURCE", ""),
        layer=os.environ.get("SFCT_HC_WORKSPACE_LAYER", ""),
    )

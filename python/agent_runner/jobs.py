import asyncio
import contextlib
import json
import logging
import os
import shutil
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import targets
from agent_runner import baseline, guard
from agent_runner import workspace as ws
from agent_runner.artifacts import (
    FIGURE_SOURCE,
    VISUAL,
    ArtifactError,
    ArtifactStore,
    Decisions,
    FilesRefused,
    front_matter,
    shape_errors,
    unfence,
    validate,
)
from agent_runner.config import Settings
from agent_runner.env import harness_env
from agent_runner.figures import Exporter, FigureError
from agent_runner.gitops import Credentials, GitError, git
from agent_runner.harness import AdapterInput, AdapterOutput, Harness, Limits, Task
from agent_runner.investigate_prompt import build_investigate_prompt
from agent_runner.models import Failure, FileChange, JobRequest, JobResult, JobState, Usage
from agent_runner.plan_prompt import build_plan_prompt, parse_plan_reply
from agent_runner.secrets_client import SecretsClient
from agent_runner.shape_prompt import build_shape_prompt
from agent_runner.spec import Figure, Spec
from agent_runner.trace import (
    EXAMPLES_PER_RULE,
    Redactor,
    TraceEntry,
    TraceSink,
    merge_tool_use,
    read_trace,
)
from agent_runner.triage import TriageError, is_rated, settled_ids, triage
from providers.model import resolve_model

log = logging.getLogger("agent_runner")

# Where a shape or investigate session writes its files, relative to its workspace: the only place it may write.
OUT_DIR = ".factory/out"
_SESSION_FILES = ("investigation.md", "decisions.json", "spec.md")

_SECRET_NAME = ("TOKEN", "KEY", "SECRET", "PASSWORD")


class HarnessRefused(Exception):
    """The environment would let a harness use a credential it must never use (see agent_runner.guard)."""


class JobManager:
    """Runs jobs in the background, keeps their state on the volume, and kills the orphaned ones.

    A job's directory holds `job.json` (state and result), `publish/` (the checkout the runner pushes
    from) and `workspace/` (the agent's copy). The runner never runs git in `workspace/` after the
    harness has started, because the agent controls that directory.
    """

    def __init__(
        self,
        settings: Settings,
        harness: Harness,
        clock: Callable[[], float] = time.time,
        environ: Mapping[str, str] | None = None,
        secrets: SecretsClient | None = None,
        artifacts: ArtifactStore | None = None,
    ) -> None:
        self._s = settings
        # Where an investigate job stores the artifact it wrote. None refuses such a job.
        self.artifacts = artifacts
        self._harness = harness
        self._clock = clock
        environ = self._environ = os.environ if environ is None else environ
        # Why no job may start, or None. The runner stays up so it can say so, instead of restarting in a loop.
        self.refusal = guard.refusal(environ, settings.model_implement)
        # Whatever a tool prints is run through this before it is stored in a trace.
        self._secret_values = [
            settings.git_token,
            *(v for k, v in environ.items() if any(w in k.upper() for w in _SECRET_NAME)),
        ]
        self._secrets = secrets or (
            SecretsClient(settings.wrapper_url, settings.redeem_key)
            if settings.wrapper_url
            else None
        )
        # The token redeemed for each running job, so its result can be scrubbed whatever path built it.
        self._job_tokens: dict[str, str] = {}
        # The workspace build each running job's harness reported, put on the job's result when it ends.
        self._job_builds: dict[str, dict] = {}
        # The example refusals each running job's sessions met, put on the job's result when it ends.
        self._job_refusals: dict[str, list[dict]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._last_poll: dict[str, float] = {}
        self._stop_reason: dict[str, str] = {}
        self._slots = asyncio.Semaphore(settings.max_jobs)
        self._creds = (
            Credentials(settings.git_username, settings.git_token) if settings.git_token else None
        )
        self._model = resolve_model(settings.model_implement)
        self._exporter = Exporter(settings.drawio_export)

    # -- storage -----------------------------------------------------------------------------------

    def _dir(self, job_id: str) -> Path:
        return self._s.jobs_dir / job_id

    def _load(self, job_id: str) -> JobState | None:
        path = self._dir(job_id) / "job.json"
        return JobState.model_validate_json(path.read_text()) if path.is_file() else None

    def _save(self, job_id: str, state: JobState) -> None:
        state.updated_at = self._clock()
        path = self._dir(job_id) / "job.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(state.model_dump_json())
        tmp.replace(path)

    def trace(self, job_id: str) -> list[TraceEntry] | None:
        """The tool-call trace of a job, live while it runs. None when the job is unknown."""
        if self._load(job_id) is None:
            return None
        return read_trace(self._dir(job_id) / "trace.jsonl")

    def _wipe(self, job_id: str) -> None:
        for sub in ("publish", "workspace"):
            shutil.rmtree(self._dir(job_id) / sub, ignore_errors=True)

    def recover(self) -> None:
        """At startup: a job that was running when the runner died is lost, and old leftovers go."""
        if not self._s.jobs_dir.is_dir():
            return
        now = self._clock()
        for job_dir in self._s.jobs_dir.iterdir():
            state = self._load(job_dir.name) if job_dir.is_dir() else None
            if state is None:
                continue
            if state.state in ("queued", "running"):
                self._lose(job_dir.name, state, "the runner restarted while the job ran")
            elif now - state.updated_at > self._s.retention_s:
                self._wipe(job_dir.name)
                if state.state != "lost":
                    shutil.rmtree(job_dir, ignore_errors=True)

    def _lose(self, job_id: str, state: JobState, why: str) -> None:
        """Marks a job lost and keeps what that attempt spent and why it ended, since a retry wipes its work."""
        state.attempts = [
            *state.attempts,
            {
                "attempt": len(state.attempts) + 1,
                "tokens": int((state.progress or {}).get("tokens_so_far") or 0),
                "error": why,
            },
        ]
        state.state = "lost"
        self._save(job_id, state)

    # -- the job API -------------------------------------------------------------------------------

    async def start(self, req: JobRequest) -> JobState:
        if self.refusal:
            raise HarnessRefused(self.refusal)
        self._last_poll[req.job_id] = self._clock()
        existing = self._load(req.job_id)
        task = self._tasks.get(req.job_id)
        if existing and existing.state in ("done", "cancelled"):
            return existing
        if existing and existing.state in ("queued", "running") and task and not task.done():
            return existing
        # Unknown, or lost: start again from the branch tip.
        self._wipe(req.job_id)
        state = JobState(state="queued", attempts=existing.attempts if existing else [])
        self._save(req.job_id, state)
        self._stop_reason.pop(req.job_id, None)
        self._tasks[req.job_id] = asyncio.create_task(self._run(req))
        return state

    def get(self, job_id: str) -> JobState | None:
        state = self._load(job_id)
        if state is not None:
            self._last_poll[job_id] = self._clock()
        return state

    async def cancel(self, job_id: str) -> JobState | None:
        state = self._load(job_id)
        if state is None:
            return None
        task = self._tasks.get(job_id)
        if task and not task.done():
            self._stop_reason[job_id] = "cancelled"
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        state = self._load(job_id)
        if state and state.state in ("queued", "running"):
            state.state = "cancelled"
            self._save(job_id, state)
        self._wipe(job_id)
        return self._load(job_id)

    async def reap(self) -> list[str]:
        """Kills every running job whose poller has been silent for too long. Its work is not pushed."""
        killed = []
        now = self._clock()
        for job_id, task in list(self._tasks.items()):
            if task.done() or now - self._last_poll.get(job_id, now) <= self._s.poller_grace_s:
                continue
            self._stop_reason[job_id] = "lost"
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            killed.append(job_id)
        return killed

    async def shutdown(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    # -- running a job -----------------------------------------------------------------------------

    def _progress(self, job_id: str, progress: dict) -> None:
        state = self._load(job_id)
        if state and state.state == "running":
            state.progress = progress
            self._save(job_id, state)

    async def _run(self, req: JobRequest) -> None:
        job_id = req.job_id
        attempts = (self._load(job_id) or JobState(state="queued")).attempts
        try:
            async with self._slots:
                self._save(job_id, JobState(state="running", attempts=attempts))
                try:
                    result, keep = await self._execute(req)
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # a bug here must not leave the job running forever
                    log.exception("job %s crashed", job_id)
                    result, keep = (
                        self._failed(req, "harness_error", f"the runner failed: {err}"),
                        False,
                    )
                if (build := self._job_builds.get(job_id)) and result.workspace is None:
                    result = result.model_copy(update={"workspace": build})
                if refusals := self._job_refusals.get(job_id):
                    result = result.model_copy(update={"refusal_examples": refusals})
                try:
                    result = self._scrubbed(result, self._job_tokens.get(job_id))
                except Exception as err:  # never log or store the unscrubbed result
                    log.error("job %s result could not be scrubbed: %s", job_id, type(err).__name__)
                    result = self._failed(
                        req, "harness_error", "the runner could not scrub the job result"
                    )
                    keep = False
                if attempts:
                    result = result.model_copy(update={"attempts_usage": attempts})
                self._save(job_id, JobState(state="done", result=result, attempts=attempts))
                if not keep:
                    self._wipe(job_id)
        except asyncio.CancelledError:
            reason = self._stop_reason.get(job_id, "lost")
            state = self._load(job_id) or JobState(state="lost", attempts=attempts)
            if reason == "cancelled":
                state.state = "cancelled"
                self._save(job_id, state)
            else:
                self._lose(job_id, state, "the runner stopped hearing from the workflow")
            if reason == "cancelled":
                self._wipe(job_id)
        finally:
            # Cancel, reap and shutdown also end here, so the token never outlives the job in memory.
            self._job_tokens.pop(job_id, None)
            self._job_builds.pop(job_id, None)
            self._job_refusals.pop(job_id, None)

    def _scrubbed(self, result: JobResult, run_token: str | None) -> JobResult:
        """Everything a job result carries, agent-chosen paths and error texts included, is redacted once here."""
        redact = Redactor([*self._secret_values, run_token or ""])
        return JobResult.model_validate(_scrub_value(result.model_dump(), redact))

    @staticmethod
    def _target_context(req: JobRequest) -> tuple[str, ...]:
        """The files the target says to read first."""
        return targets.load().get(req.repo.target).context if req.repo.target else ()

    @staticmethod
    def _target_verify(req: JobRequest) -> tuple[str, ...]:
        """The commands the target says to run before handing back."""
        return targets.load().get(req.repo.target).verify if req.repo.target else ()

    def _clone_source(self, req: JobRequest) -> tuple[str, str | None]:
        """Where to clone from and the real remote to push to. A target with a mirror clones from the mirror and
        pushes to its project on the code host. With no target the stack's own clone URL is both."""
        if not req.repo.target:
            return self._s.git_clone_url, None
        tgt = targets.load().get(req.repo.target)
        if not tgt.mirror:
            return self._s.git_clone_url, None
        mirror = self._s.mirror_root / f"{tgt.mirror}.git"
        if not mirror.is_dir():
            raise targets.TargetError(
                f"the mirror for target {tgt.id} is not available (run the mirror sync)"
            )
        if not tgt.project:
            raise targets.TargetError(f"target {tgt.id} has a mirror but no project to push to")
        return str(mirror), f"{self._s.git_host_url}/{tgt.project}.git"

    @staticmethod
    def _failed(req: JobRequest, reason: str, message: str, **extra) -> JobResult:
        return JobResult(
            outcome="failed",
            failure=Failure(reason=reason, message=message),
            branch=req.repo.branch,
            **extra,
        )

    async def _execute(self, req: JobRequest) -> tuple[JobResult, bool]:
        """Returns the result and whether the job directory must be kept for a person to recover."""
        job_dir = self._dir(req.job_id)
        publish, workspace = job_dir / "publish", job_dir / "workspace"
        base, branch = req.repo.base, req.repo.branch
        workdir = req.repo.workdir
        if req.kind == "preflight":
            return await self._preflight(req, workspace), False
        if req.kind == "baseline":
            return await self._baseline(req, publish), False
        if req.kind == "investigate":
            return await self._investigate(req, publish, workspace), False
        if req.kind == "shape":
            return await self._shape(req, publish, workspace), False
        try:
            source, upstream = self._clone_source(req)
        except targets.TargetError as err:
            return self._failed(req, "git_failed", str(err)), False
        try:
            branch_commits = await ws.clone_branch(
                source, base, branch, publish, self._creds, upstream
            )
            if await ws.tip_has_job(publish, req.job_id):
                return await self._already_published(req, publish), False
            if workdir:
                targets.resolve_workdir(publish, workdir)
            await ws.make_workspace(publish, workspace, workdir)
        except targets.TargetError as err:
            return self._failed(req, "git_failed", str(err)), False
        except GitError as err:
            return self._failed(
                req, "git_failed", f"git could not prepare the workspace: {err}"
            ), False

        out, tool_calls = await self._run_harness(req, workspace, branch_commits)
        stats = {"turns": out.turns, "tool_calls": tool_calls, "tool_use": out.tool_use}
        if req.kind == "plan":
            # A plan changes nothing, so there is nothing to mirror, stage, commit or push.
            return self._plan_result(req, out, tool_calls), False
        try:
            ws.mirror(workspace, publish, workdir)
        except ws.UnsafeWorkspace as err:
            return self._failed(
                req, "harness_error", str(err), summary=out.summary, usage=out.usage, **stats
            ), False
        try:
            files = await ws.stage(publish)
            # A session that was talked into writing a credential into a file must not get it onto a branch.
            leaked = await ws.staged_secret(
                publish, [*self._secret_values, self._job_tokens.get(req.job_id) or ""]
            )
            if leaked:
                return self._failed(
                    req,
                    "harness_error",
                    f"the staged content holds {leaked}, so nothing was committed or pushed",
                    summary=out.summary,
                    usage=out.usage,
                    **stats,
                ), False
            if files:
                sha = await ws.commit(publish, self._message(req), req.job_id)
                await ws.push(publish, branch, self._creds)
            else:
                sha = await ws.head_sha(publish) if branch_commits > 0 else None
            count = await ws.commits_ahead(publish, base)
        except GitError as err:
            message = f"git could not publish the branch: {err}"
            return self._failed(
                req, "git_failed", message, summary=out.summary, usage=out.usage, **stats
            ), True
        return self._result(req, out, sha, count, files, branch_commits, tool_calls), False

    async def _baseline(self, req: JobRequest, publish: Path) -> JobResult:
        """Runs the target's verify commands at the pinned commit, with no model and none of the runner's secrets, and stores
        `baseline.json`. A red base is a result, not a failure. A complete baseline is reused by the next run of the same
        target, commit and command set."""
        if self.artifacts is None:
            return self._failed(req, "harness_error", "the runner has no artifact store")
        if not req.repo.target or not req.base_sha:
            return self._failed(req, "git_failed", "a baseline needs a target and a pinned commit")
        commands = self._target_verify(req)
        if not commands:
            return JobResult(
                outcome="done", summary="The target has no verify commands.", branch=req.repo.branch
            )
        target, sha = req.repo.target, req.base_sha
        cached = baseline.cache_path(
            self._s.artifacts_dir, target, sha, baseline.commands_hash(commands)
        )
        body = baseline.read_cache(cached)
        if body is not None:
            body = {**body, "reused": True}
        else:
            try:
                source, upstream = self._clone_source(req)
                await ws.clone_at(source, sha, publish, None if upstream else self._creds)
            except targets.TargetError as err:
                return self._failed(req, "git_failed", str(err))
            except GitError as err:
                return self._failed(
                    req, "git_failed", f"git could not prepare the workspace: {err}"
                )
            home = publish.parent / "home"
            home.mkdir(exist_ok=True)
            # No token of the runner's reaches a command that the repo, not the engine, wrote.
            env = {
                "PATH": self._environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home),
                "LANG": "C.UTF-8",
            }
            started, checks = self._clock(), []
            for command in commands:
                checks.append(await baseline.run_check(command, publish, env, req.limits.timeout_s))
            body = baseline.record(
                target=target,
                base_sha=sha,
                commands=commands,
                checks=checks,
                started_at=started,
                finished_at=self._clock(),
            )
            if body["status"] == "complete":
                baseline.write_cache(cached, body)
        text = json.dumps(body)
        try:
            stored = self.artifacts.put(
                req.run_id,
                "baseline.json",
                text,
                writer="engine",
                step="baseline",
                job_id=req.job_id,
                redact=tuple(self._secret_values),
            )
        except ArtifactError as err:
            return self._failed(req, "harness_error", f"the artifact was refused: {err.reason}")
        ref = {
            "name": stored.name,
            "version": stored.version,
            "sha256": stored.sha256,
            "head": {
                **baseline.head(body),
                "require_green": targets.load().get(target).baseline_require_green,
            },
        }
        return JobResult(
            outcome="done",
            summary=f"Baseline {body['status']}: {body['red']} of {len(body['checks'])} checks red.",
            branch=req.repo.branch,
            artifact=ref,
            artifacts=[ref],
        )

    async def _investigate(self, req: JobRequest, publish: Path, workspace: Path) -> JobResult:
        """A session at the pinned commit that may change nothing but `.factory/out/investigation.md`."""

        def prompt(sha, answered, errors):
            return build_investigate_prompt(req.ticket, sha, req.feedback, errors)

        def produce(files, sha):
            refused = _refusals(files, ("investigation.md",))
            if "investigation.md" not in refused:
                try:
                    validate("investigation.md", files["investigation.md"], base_sha=sha)
                except ArtifactError as err:
                    refused["investigation.md"] = err.detail or [err.reason]
            if refused:
                raise FilesRefused(refused)
            return [("investigation.md", files["investigation.md"])]

        return await self._artifact_job(req, publish, workspace, "investigate", (), prompt, produce)

    async def _shape(self, req: JobRequest, publish: Path, workspace: Path) -> JobResult:
        """A session that may change nothing but the files it writes under `.factory/out`: `decisions.json`, `spec.md`
        and one `visual-<id>.html` per decision that names one. A person's answers are staged for it, and a file that
        closes a decision nobody answered is refused."""
        store = self.artifacts

        def prompt(sha, answered, errors):
            return build_shape_prompt(
                req.ticket,
                sha,
                answered,
                req.revise,
                errors,
                req.spec_template,
                figures=self._exporter.enabled,
            )

        def produce(files, sha):
            refused = _refusals(files, ("decisions.json", "spec.md"))
            for name in ("decisions.json", "spec.md"):
                if name in refused:
                    continue
                try:
                    validate(name, files[name])
                except ArtifactError as err:
                    refused[name] = err.detail or [err.reason]
            sent = {n for n in files if VISUAL.fullmatch(n)}
            if "decisions.json" not in refused:
                decisions = Decisions.model_validate_json(files["decisions.json"])
                answered = _answered(store, req.run_id)
                last = answered[-1] if answered else set()
                before = set().union(*answered) if answered else set()
                prior = _latest_spec(store, req.run_id)
                reopens, pending = _reopened(store, req.run_id, answered)
                if errors := shape_errors(decisions, before, last, settled_ids(prior)):
                    refused["decisions.json"] = errors
                wanted = {d.visual.artifact for d in decisions.decisions if d.visual}
                for n in sorted(wanted - sent):
                    refused[n] = ["a decision names this file but it was not written"]
                if stray := sent - wanted:
                    refused["decisions.json"] = refused.get("decisions.json", []) + [
                        f"{n} was written but no decision names it: give its decision "
                        f'`"visual": {{"artifact": "{n}"}}`'
                        for n in sorted(stray)
                    ]
            for n in sorted(sent):
                if n in refused:
                    continue
                try:
                    validate(n, files[n])
                except ArtifactError as err:
                    refused[n] = err.detail or [err.reason]
            figures, drawn = [], []
            if "decisions.json" not in refused:
                figures, drawn = self._figures(
                    decisions, files, refused, _latest_spec(store, req.run_id), req.run_id
                )
            if refused:
                raise FilesRefused(refused)
            stored = [(n, files[n]) for n in ("decisions.json", "spec.md", *sorted(sent))]
            stored += drawn
            if not is_rated(decisions):
                return stored
            # Rated decisions are triaged by the engine: the cut sets which a person is asked, the agent decides
            # the rest, and `spec.json` is the spec the gate reads. The decisions view is rewritten to match.
            try:
                spec, view = triage(
                    decisions,
                    files["spec.md"],
                    answered_by=_answerers(store, req.run_id),
                    prior=prior,
                    reopens=reopens,
                    pending=pending,
                    given=_given(store, req.run_id),
                    figures=figures,
                    template=req.spec_template,
                    destination=req.spec_destination,
                )
            except TriageError as err:
                raise FilesRefused({"decisions.json": [str(err)]}) from err
            return [
                ("decisions.json", view.model_dump_json(indent=1, exclude_none=True)),
                *stored[1:],
                ("spec.json", spec.model_dump_json(indent=1, exclude_none=True), "engine"),
            ]

        names = (
            "investigation.md",
            "decisions.json",
            "answers.json",
            "feedback.json",
            "reopens.json",
            *(f.source for f in (_latest_spec(store, req.run_id) or _NO_SPEC).figures),
        )
        return await self._artifact_job(req, publish, workspace, "shape", names, prompt, produce)

    def _figures(
        self,
        decisions: Decisions,
        files: dict[str, str],
        refused: dict[str, list[str]],
        prior: Spec | None,
        run_id: str,
    ) -> tuple[list[Figure], list[tuple]]:
        """The spec's figures and the files to store for them. A figure the session drew is stored with the image the
        engine exported from it, and only when its source differs from the stored one, so a round that leaves a figure
        alone stores nothing and a figure that was drawn again is marked changed. A figure a person wrote a note on
        must have been redrawn."""
        store = self.artifacts
        wanted = {f"figure-{f.id}.drawio" for f in decisions.figures}
        sent = {n for n in files if FIGURE_SOURCE.fullmatch(n)}
        for n in sorted(wanted - sent):
            refused[n] = ["a figure is listed in decisions.json but it was not written"]
        for n in sorted(sent - wanted):
            refused[n] = [
                "it was written but decisions.json does not list it: add it to `figures` "
                f'as `{{"id": "{n.removeprefix("figure-").removesuffix(".drawio")}", "title": "..."}}`'
            ]
        noted = _noted(store, run_id)
        figures, drawn = [], []
        for f in decisions.figures:
            source = f"figure-{f.id}.drawio"
            if source in refused or source not in files:
                continue
            image = source + ".svg"
            try:
                record, was = store.get(run_id, source)
            except ArtifactError:
                record, was = None, None
            if was == files[source]:
                # A note counts only while the figure is older than it: a later round that left the redrawn figure
                # alone, such as sending the spec back, must not ask for another redraw.
                if f.id in noted and noted[f.id][1] > record.at:
                    refused[source] = [
                        f"a person wrote a note on this figure ({noted[f.id][0]!r}) and it was not redrawn"
                    ]
                    continue
                figures.append(Figure(id=f.id, title=f.title, source=source, image=image))
                continue
            try:
                svg = self._exporter.export(files[source])
            except FigureError as err:
                refused[source] = [str(err)]
                continue
            figures.append(
                Figure(id=f.id, title=f.title, source=source, image=image, changed=was is not None)
            )
            drawn += [(source, files[source]), (image, svg, "engine")]
        return figures, drawn

    async def _artifact_job(
        self, req, publish, workspace, step, stage, prompt_for, produce
    ) -> JobResult:
        """A session at the pinned commit whose result is one or more files it writes under `.factory/out`. The files
        are checked, the session gets one repair attempt naming only the files that failed (the others stay on disk as
        they were), and the artifacts are stored as session artifacts of the run. What the session says is not read."""
        if self.artifacts is None:
            return self._failed(req, "harness_error", "the runner has no artifact store")
        try:
            source, upstream = self._clone_source(req)
            sha = await ws.clone_at(
                source,
                req.base_sha or f"origin/{req.repo.base}",
                publish,
                None if upstream else self._creds,
            )
            await ws.make_workspace(publish, workspace)
        except targets.TargetError as err:
            return self._failed(req, "git_failed", str(err))
        except GitError as err:
            return self._failed(req, "git_failed", f"git could not prepare the workspace: {err}")
        context = workspace / ".factory"
        context.mkdir()
        # The runs in flight, for the session to weigh. Nothing fills it until the domain state table exists.
        (context / "in-flight.json").write_text(json.dumps({"runs": []}))
        answered = False
        for name in stage:
            try:
                _, text = self.artifacts.get(req.run_id, name)
            except ArtifactError:
                continue
            (context / name).write_text(text)
            answered = answered or name == "answers.json"
        out_dir = workspace / OUT_DIR
        out_dir.mkdir()
        usage, turns, calls, errors = Usage(), 0, 0, None
        tool_use: dict | None = None
        for _ in range(2):
            prompt = prompt_for(sha, answered, errors)
            out, made = await self._run_harness(req, workspace, 0, prompt=prompt)
            usage, turns, calls = _add_usage(usage, out.usage), turns + out.turns, calls + made
            tool_use = merge_tool_use(tool_use, out.tool_use)
            if out.outcome != "done":
                return self._failed(
                    req,
                    out.failure.reason if out.failure else "harness_error",
                    out.failure.message if out.failure else f"the {step} session did not finish",
                    usage=usage,
                    turns=turns,
                    tool_calls=calls,
                    tool_use=tool_use,
                )
            try:
                produced = await asyncio.to_thread(produce, _session_files(out_dir), sha)
            except FilesRefused as err:
                errors = err.files
                continue
            refs = []
            try:
                for name, text, *by in produced:
                    stored = self.artifacts.put(
                        req.run_id,
                        name,
                        text,
                        writer=by[0] if by else "session",
                        step=step,
                        job_id=req.job_id,
                        redact=(self._job_tokens.get(req.job_id) or "",),
                    )
                    refs.append(
                        {
                            "name": stored.name,
                            "version": stored.version,
                            "sha256": stored.sha256,
                            "head": _head(name, text),
                        }
                    )
            except ArtifactError as err:
                return self._failed(
                    req, "harness_error", f"the artifact was refused: {err.reason}", usage=usage
                )
            return JobResult(
                outcome="done",
                summary="Stored "
                + ", ".join(f"{r['name']} version {r['version']}" for r in refs)
                + ".",
                usage=usage,
                cost_usd=out.cost_usd,
                log_tail=out.log_tail[-2000:],
                branch=req.repo.branch,
                turns=turns,
                tool_calls=calls,
                tool_use=tool_use,
                artifact=refs[0],
                artifacts=refs,
            )
        return self._failed(
            req,
            "harness_error",
            "the session's files failed validation twice: "
            + "; ".join(f"{n}: {e}" for n, errs in (errors or {}).items() for e in errs),
            usage=usage,
            turns=turns,
            tool_calls=calls,
            tool_use=tool_use,
            log_tail=_head_and_tail(json.dumps(errors or {}, indent=1)),
        )

    async def _preflight(self, req: JobRequest, workspace: Path) -> JobResult:
        """Checks the lab host before any model runs. A harness that cannot run the script skips the check."""
        if not getattr(self._harness, "runs_preflight", False):
            return JobResult(
                outcome="done",
                summary="Preflight skipped: this harness has no lab host to check.",
                branch=req.repo.branch,
            )
        workspace.mkdir(parents=True, exist_ok=True)
        out, _ = await self._run_harness(req, workspace, 0)
        return JobResult(
            outcome=out.outcome,
            summary=out.summary,
            failure=out.failure,
            log_tail=out.log_tail[-2000:],
            branch=req.repo.branch,
        )

    async def _run_harness(
        self, req: JobRequest, workspace: Path, branch_commits: int, prompt: str | None = None
    ) -> tuple[AdapterOutput, int]:
        """Runs the harness under the job's wall clock. Returns its output and how many tool calls it made."""
        trace_path = self._dir(req.job_id) / "trace.jsonl"
        trace_path.unlink(missing_ok=True)
        run_token = None
        if req.secret_handle and req.kind != "preflight":
            if self._secrets is None:
                return AdapterOutput(
                    "failed",
                    failure=Failure(reason="harness_error", message="redeeming is not configured"),
                ), 0
            try:
                run_token = await self._secrets.redeem(req.secret_handle)
            except Exception as err:
                # The message names the failure class only: nothing about the handle or the token.
                log.warning("redeeming the run token failed: %s", type(err).__name__)
                return AdapterOutput(
                    "failed",
                    failure=Failure(
                        reason="harness_error", message="the run token could not be redeemed"
                    ),
                ), 0
            if run_token is None:
                return AdapterOutput(
                    "failed",
                    failure=Failure(
                        reason="harness_error", message="the run token handle was spent or expired"
                    ),
                ), 0
        if run_token:
            self._job_tokens[req.job_id] = run_token
        # Redacts this job's token too, so a tool that echoes it leaves only `***` in the trace.
        redact = Redactor([*self._secret_values, run_token or ""])
        sink = TraceSink(trace_path, redact, self._clock)
        run_as = None
        if self._s.harness_uid is not None:
            run_as = (self._s.harness_uid, self._s.harness_gid or self._s.harness_uid)
        env = harness_env(
            self._model,
            workspace,
            self._environ,
            inference_url=self._s.inference_url,
            run_id=req.run_id,
            job_id=req.job_id,
        )
        # The same rule as the startup check, on the exact environment the process will get.
        if reason := guard.refusal(env, self._s.model_implement):
            return AdapterOutput(
                "failed", failure=Failure(reason="harness_error", message=reason)
            ), 0
        plan_job = req.kind == "plan"
        inp = AdapterInput(
            workspace=workspace,
            task=Task(
                req.ticket,
                req.plan_md,
                req.feedback,
                req.answers,
                req.allow_questions,
                branch_commits,
                prompt=build_plan_prompt(
                    req.ticket, req.digest or {}, req.feedback, req.answers, req.allow_questions
                )
                if plan_job
                else prompt,
                read_only=plan_job or req.kind in ("investigate", "shape"),
                out_dir=OUT_DIR if req.kind in ("investigate", "shape") else None,
                preflight=req.kind == "preflight",
            ),
            limits=Limits(req.limits.max_tokens, req.limits.timeout_s, self._s.max_turns or None),
            model=self._s.model_implement,
            base_url=env["ANTHROPIC_BASE_URL"],
            via_gateway=bool(self._s.inference_url),
            progress=lambda p: self._progress(req.job_id, p),
            env=env,
            trace=sink,
            run_as=run_as,
            run_token=run_token,
            claude_model=req.claude_model,
            claude_effort=req.claude_effort,
            workdir=req.repo.workdir,
            context=self._target_context(req),
            verify=self._target_verify(req),
            run_id=req.run_id,
            job_id=req.job_id,
        )
        try:
            if run_as is not None:
                ws.chown_tree(workspace, *run_as)
            out = await asyncio.wait_for(self._harness.run(inp), req.limits.timeout_s)
        except TimeoutError:
            failure = Failure(
                reason="timeout",
                message=f"the harness did not finish within {req.limits.timeout_s}s",
            )
            out = AdapterOutput("failed", failure=failure)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            log.exception("harness crashed")
            out = AdapterOutput(
                "failed",
                failure=Failure(reason="harness_error", message=f"the harness crashed: {err}"),
            )
        if out.workspace:
            self._job_builds[req.job_id] = out.workspace
        sink.tool_use.allow_refused(out.permission_denials)
        out.tool_use = sink.tool_use.snapshot()
        self._keep_refusals(req.job_id, sink.tool_use.examples())
        return out, sink.tool_calls

    def _keep_refusals(self, job_id: str, examples: list[dict]) -> None:
        """Adds one session's examples to the job's, still the first few per rule when a job runs two sessions."""
        kept = self._job_refusals.setdefault(job_id, [])
        for example in examples:
            if sum(e["rule"] == example["rule"] for e in kept) < EXAMPLES_PER_RULE:
                kept.append(example)

    @staticmethod
    def _plan_result(req: JobRequest, out: AdapterOutput, tool_calls: int) -> JobResult:
        plan = None
        if out.outcome == "done":
            plan = parse_plan_reply(out.summary)
            if plan["outcome"] == "questions" and not req.allow_questions:
                plan = {
                    "outcome": "plan",
                    "plan_md": out.summary.strip(),
                    "confidence": "low",
                }
        return JobResult(
            outcome=out.outcome,
            summary=out.summary,
            failure=out.failure,
            usage=out.usage,
            cost_usd=out.cost_usd,
            log_tail=out.log_tail[-2000:],
            branch=req.repo.branch,
            turns=out.turns,
            tool_calls=tool_calls,
            tool_use=out.tool_use,
            plan=plan,
        )

    @staticmethod
    def _message(req: JobRequest) -> str:
        label = req.ticket.get("key") or req.ticket.get("id") or "ticket"
        return f"Apply the agent change for {label}"

    @staticmethod
    def _result(
        req: JobRequest,
        out: AdapterOutput,
        sha: str | None,
        count: int,
        files: list[FileChange],
        branch_commits: int,
        tool_calls: int,
    ) -> JobResult:
        outcome, failure, summary = out.outcome, out.failure, out.summary
        if outcome == "done" and not files and branch_commits == 0:
            # The harness finished normally but the branch does not differ from the base.
            outcome, failure = (
                "failed",
                Failure(
                    reason="no_changes", message="the agent finished without changing any file"
                ),
            )
        elif outcome == "done" and not files:
            summary = (
                f"{summary} Nothing new to add to the {branch_commits} earlier commit(s).".strip()
            )
        return JobResult(
            outcome=outcome,
            summary=summary,
            questions=out.questions,
            failure=failure,
            usage=out.usage,
            cost_usd=out.cost_usd,
            log_tail=out.log_tail[-2000:],
            branch=req.repo.branch,
            commit_sha=sha,
            commit_count=count,
            files_changed=files,
            turns=out.turns,
            tool_calls=tool_calls,
            tool_use=out.tool_use,
        )

    async def _already_published(self, req: JobRequest, publish: Path) -> JobResult:
        """A retry whose result was lost: the branch tip already carries this job's trailer."""
        files = ws.parse_numstat(await git(["diff", "--numstat", "HEAD^", "HEAD"], cwd=publish))
        return JobResult(
            outcome="done",
            summary="This job had already pushed its commit, so the harness was not run again.",
            branch=req.repo.branch,
            commit_sha=await ws.head_sha(publish),
            commit_count=await ws.commits_ahead(publish, req.repo.base),
            files_changed=files,
        )


async def reaper(manager: JobManager, interval_s: float = 5.0) -> None:
    while True:
        await asyncio.sleep(interval_s)
        with contextlib.suppress(Exception):
            await manager.reap()


def _head(name: str, content: str) -> dict:
    """What the workflow may read of a stored artifact without fetching it: the front matter, or the open decisions."""
    if name == "investigation.md":
        return front_matter(content)[0]
    if name == "decisions.json":
        parsed = Decisions.model_validate_json(content)
        return {"open": [d.id for d in parsed.decisions if d.status == "open"]}
    if name == "spec.json":
        spec = Spec.model_validate_json(content)
        return {
            "open": [d.id for d in spec.decisions if d.status == "open"],
            "blocking": spec.blocking(),
            "version": spec.version,
            "counts": spec.counts.model_dump(),
            "held": [d.id for d in spec.decisions if d.status == "held"],
            "figures": [f.id for f in spec.figures],
            "reopenable": [
                d.id for d in spec.decisions if d.tier != "fact" and d.status == "closed"
            ],
        }
    return {}


_NO_SPEC = Spec.model_construct(figures=[])


def _noted(store: ArtifactStore | None, run_id: str) -> dict[str, tuple[str, float]]:
    """The notes a person wrote on figures in the newest round of answers, by figure id, with when it was stored."""
    if store is None:
        return {}
    try:
        record, text = store.get(run_id, "answers.json")
    except ArtifactError:
        return {}
    return {
        n["figure_id"]: (n["text"], record.at) for n in json.loads(text).get("figure_notes", [])
    }


def _latest_spec(store: ArtifactStore | None, run_id: str) -> Spec | None:
    """The newest `spec.json` of the run, which the next round's version grows from."""
    if store is None:
        return None
    try:
        _, text = store.get(run_id, "spec.json")
    except ArtifactError:
        return None
    return Spec.model_validate_json(text)


def _answerers(store: ArtifactStore | None, run_id: str) -> dict[str, str]:
    """Who answered each decision, a person or the agent's auto review, from every round of answers."""
    who: dict[str, str] = {}
    if store is None:
        return who
    for entry in store.listing(run_id):
        if entry["name"] != "answers.json":
            continue
        for v in entry["versions"]:
            _, text = store.get(run_id, "answers.json", v["version"])
            for a in json.loads(text)["answers"]:
                who[a["decision_id"]] = a.get("answered_by", "person")
    return who


def _given(store: ArtifactStore | None, run_id: str) -> dict[str, str]:
    """What each answered decision was answered with, the option id or the person's own words, newest round winning."""
    given: dict[str, str] = {}
    if store is None:
        return given
    for entry in store.listing(run_id):
        if entry["name"] != "answers.json":
            continue
        for v in entry["versions"]:
            _, text = store.get(run_id, "answers.json", v["version"])
            for a in json.loads(text)["answers"]:
                given[a["decision_id"]] = a.get("option_id") or a.get("text")
    return given


def _reopened(
    store: ArtifactStore | None, run_id: str, answered: list[set[str]]
) -> tuple[dict[str, int], set[str]]:
    """How often a person reopened each decision, and which of them no round of answers has covered since.
    `answered` is each round of answers, oldest first, so the rounds after `after_answers` are `answered[after:]`."""
    counts: dict[str, int] = {}
    pending: set[str] = set()
    if store is None:
        return counts, pending
    for entry in store.listing(run_id):
        if entry["name"] != "reopens.json":
            continue
        for v in entry["versions"]:
            _, text = store.get(run_id, "reopens.json", v["version"])
            body = json.loads(text)
            later = set().union(*answered[body["after_answers"] :])
            for decision_id in body["decisions"]:
                counts[decision_id] = counts.get(decision_id, 0) + 1
                if decision_id not in later:
                    pending.add(decision_id)
                else:
                    pending.discard(decision_id)
    return counts, pending


def _answered(store: ArtifactStore | None, run_id: str) -> list[set[str]]:
    """The decision ids each round of answers covered, oldest first."""
    if store is None:
        return []
    rounds = []
    for entry in store.listing(run_id):
        if entry["name"] != "answers.json":
            continue
        for v in entry["versions"]:
            _, text = store.get(run_id, "answers.json", v["version"])
            rounds.append({a["decision_id"] for a in json.loads(text)["answers"]})
    return rounds


def _add_usage(a: Usage, b: Usage) -> Usage:
    return Usage(
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        cache_read_tokens=a.cache_read_tokens + b.cache_read_tokens,
        cache_creation_tokens=a.cache_creation_tokens + b.cache_creation_tokens,
        requests=a.requests + b.requests,
        model=b.model or a.model,
        effort=b.effort or a.effort,
    )


def _head_and_tail(text: str, limit: int = 2000) -> str:
    """The text cut to `limit` characters, keeping the start, where a missing marker shows, and the end."""
    if len(text) <= limit:
        return text
    mark = "\n...\n"
    head = limit // 3
    return text[:head] + mark + text[-(limit - head - len(mark)) :]


def _session_files(out_dir: Path) -> dict[str, str]:
    """What the session wrote under `.factory/out`, by name. Only plain files with a name an artifact may have are read,
    so a link the session left to a file outside the workspace is never followed."""
    files = {}
    for path in sorted(out_dir.iterdir()):
        if path.is_symlink() or not path.is_file():
            continue
        if (
            path.name in _SESSION_FILES
            or VISUAL.fullmatch(path.name)
            or FIGURE_SOURCE.fullmatch(path.name)
        ):
            files[path.name] = unfence(path.read_text(errors="replace"))
    return files


def _refusals(files: dict[str, str], required: tuple[str, ...]) -> dict[str, list[str]]:
    return {n: [f"it was not written to {OUT_DIR}/{n}"] for n in required if n not in files}


def _scrub_value(value, redact: Callable[[str], str]):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_scrub_value(v, redact) for v in value]
    if isinstance(value, dict):
        return {redact(k): _scrub_value(v, redact) for k, v in value.items()}
    return value

import asyncio
import contextlib
import hmac
import json
import logging
import math
import re
import time
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import UTC, datetime

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from inference_gateway.config import Settings
from inference_gateway.gate import Gate
from inference_gateway.ledger import Ledger
from inference_gateway.usage import UsageReader
from providers.model import ModelConfigError, resolve_model

log = logging.getLogger("inference_gateway")

WINDOW_S = 60.0
_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
# What Claude Code retries about ten times over three minutes: 401, 429 and every 5xx. The one status it
# does not retry, and prints the message of, is 402, so that is how a run is stopped. A harness reaches the
# gateway through a /run/<run_id> path, and gets 402 for every refusal that would otherwise be retried.
STOP_STATUS = 402
_FORWARD_HEADERS = (
    "content-type",
    "accept",
    "anthropic-version",
    "anthropic-beta",
    "x-sim-scenario",
)
_RETURN_HEADERS = ("content-type", "retry-after", "request-id", "anthropic-request-id")


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


def error_response(
    status: int, message: str, kind: str | None = None, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    kind = kind or (
        "api_error"
        if status >= 500
        else "rate_limit_error"
        if status == 429
        else "invalid_request_error"
    )
    return JSONResponse(
        status_code=status,
        content={"type": "error", "error": {"type": kind, "message": message}},
        headers=dict(headers or {}),
    )


class Gateway:
    """The one place every model call goes through: it routes by model prefix, counts tokens, and enforces the limits.

    A call is refused, before it reaches a model, when its job has no allowance or has spent it (budget), or when
    the token window of the last minute is full (shared rate limit). Refusals never touch the upstream.
    """

    def __init__(
        self,
        settings: Settings,
        env: Mapping[str, str],
        clock: Callable[[], float] = time.time,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._s = settings
        self._env = env
        self._clock = clock
        self.ledger = Ledger(settings.db_path, clock)
        self.gate = Gate(settings.max_concurrent)
        self.tpm_limit = settings.tpm_limit
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.upstream_timeout_s, connect=10.0), transport=transport
        )

    async def aclose(self) -> None:
        await self._http.aclose()
        self.ledger.close()

    # -- the token window ---------------------------------------------------------------------------

    def window_tokens(self) -> int:
        return sum(tokens for _, tokens in self.ledger.rows_since(self._clock() - WINDOW_S))

    def blocked_until(self) -> float | None:
        """When the window next has room, or None. Read off the rows of the last minute, so a restart keeps it."""
        if self.tpm_limit <= 0:
            return None
        rows = self.ledger.rows_since(self._clock() - WINDOW_S)
        total = sum(tokens for _, tokens in rows)
        if total < self.tpm_limit:
            return None
        for ts, tokens in rows:
            total -= tokens
            if total < self.tpm_limit:
                return ts + WINDOW_S
        return None

    def status(self) -> dict:
        blocked = self.blocked_until()
        return {
            "window_tokens": self.window_tokens(),
            "tpm_limit": self.tpm_limit,
            "window_s": int(WINDOW_S),
            "in_flight": self.gate.in_flight,
            "queued": self.gate.queued,
            "max_concurrent": self.gate.max_concurrent,
            "blocked_until": iso(blocked) if blocked is not None else None,
        }

    def set_limits(self, tokens_per_minute: int | None, max_concurrent: int | None) -> None:
        if tokens_per_minute is not None:
            self.tpm_limit = tokens_per_minute
        if max_concurrent is not None:
            self.gate.max_concurrent = max_concurrent
            self.gate.wake()

    def check_key(self, supplied: str | None) -> bool:
        return bool(
            self._s.integration_key
            and supplied
            and hmac.compare_digest(supplied, self._s.integration_key)
        )

    # -- one model call -----------------------------------------------------------------------------

    def _refusal(self, run_id: str, job_id: str, harness: bool) -> JSONResponse | None:
        """The answer for a call that must not reach a model, or None to let it through."""
        allowance = self.ledger.allowance(run_id, job_id)
        if allowance is None:
            return error_response(
                STOP_STATUS,
                "This job has no token allowance, so the inference gateway refused the call. [gateway:no_allowance]",
            )
        spent = self.ledger.usage(run_id, job_id).total
        if spent >= allowance:
            return error_response(
                STOP_STATUS,
                f"The token allowance of this job is spent ({spent:,} of {allowance:,} tokens). Stop here. [gateway:budget]",
            )
        blocked = self.blocked_until()
        if blocked is not None:
            wait = max(1, math.ceil(blocked - self._clock()))
            message = f"The shared inference limit of {self.tpm_limit:,} tokens a minute is reached, try again in {wait}s. [gateway:rate_limit]"
            if harness:
                return error_response(STOP_STATUS, message)
            return error_response(429, message, headers={"retry-after": str(wait)})
        return None

    async def handle(self, request: Request, path_run: str | None) -> Response:
        harness = path_run is not None
        run_id = path_run or request.headers.get("x-run-id", "")
        job_id = request.headers.get("x-job-id", "")
        if not _ID.fullmatch(run_id) or not _ID.fullmatch(job_id):
            return error_response(
                400,
                "A model call needs a run (X-Run-Id or a /run/<run_id> path) and a job (X-Job-Id).",
            )
        raw = await request.body()
        try:
            body = json.loads(raw)
            spec = body["model"]
            target = resolve_model(spec, self._env)
        except ModelConfigError as err:
            return error_response(400, str(err))
        except (ValueError, KeyError, TypeError):
            return error_response(400, "The request is not a Messages request with a model.")
        if target.key_var and not self._env.get(target.key_var):
            return error_response(
                400, f"{target.provider} needs {target.key_var}, which is not set on the gateway"
            )
        body["model"] = target.model

        if (refused := self._refusal(run_id, job_id, harness)) is not None:
            self._note(run_id, job_id, spec, refused.status_code)
            return refused
        slot = await self._slot(request)
        if slot == "gone":
            return Response(status_code=499)
        if slot == "timeout":
            self._note(run_id, job_id, spec, 429)
            return error_response(429, "The inference queue is full, try again shortly.")
        # What was true when the call joined the queue may not hold now, so it is checked again with the slot in hand.
        if (refused := self._refusal(run_id, job_id, harness)) is not None:
            self.gate.release()
            self._note(run_id, job_id, spec, refused.status_code)
            return refused
        return await self._forward(request, run_id, job_id, spec, target, body, len(raw), harness)

    async def _slot(self, request: Request) -> str:
        """Waits for a concurrency slot: `ok`, `timeout` when the queue wait ran out, or `gone` when the client left."""
        acquire = asyncio.ensure_future(self.gate.acquire(self._s.queue_wait_s))
        watch = asyncio.ensure_future(_disconnected(request))
        try:
            await asyncio.wait({acquire, watch}, return_when=asyncio.FIRST_COMPLETED)
            if acquire.done():
                return "ok" if acquire.result() else "timeout"
            acquire.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await acquire
            return "gone"
        finally:
            watch.cancel()
            if not acquire.done():
                acquire.cancel()

    def _note(self, run_id: str, job_id: str, model: str, status: int) -> None:
        self.ledger.record(run_id, job_id, model, 0, 0, status, False)

    async def _forward(
        self,
        request: Request,
        run_id: str,
        job_id: str,
        spec: str,
        target,
        body: dict,
        request_chars: int,
        harness: bool,
    ) -> Response:
        headers = {k: v for k, v in request.headers.items() if k.lower() in _FORWARD_HEADERS}
        headers["accept-encoding"] = "identity"
        if target.key_var:
            headers["x-api-key"] = self._env[target.key_var]
        if "anthropic-version" not in {k.lower() for k in headers}:
            headers["anthropic-version"] = "2023-06-01"
        upstream_request = self._http.build_request(
            "POST", f"{target.base_url}/v1/messages", headers=headers, json=body
        )
        send = asyncio.ensure_future(self._http.send(upstream_request, stream=True))
        watch = asyncio.ensure_future(_disconnected(request))
        try:
            done, _ = await asyncio.wait(
                {send, watch},
                timeout=self._s.upstream_timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if send not in done:
                # The client left, or the model sent no headers in time. Either way the generation must stop.
                send.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await send
                self.gate.release()
                if watch in done:
                    self.ledger.record(run_id, job_id, spec, 0, 0, 499, True)
                    return Response(status_code=499)
                return self._stalled(run_id, job_id, spec, harness)
            upstream = send.result()
        except httpx.HTTPError as err:
            self.gate.release()
            self.ledger.record(run_id, job_id, spec, 0, 0, 502, False)
            return error_response(
                502, f"The {target.provider} model server could not be reached: {err}"
            )
        except BaseException:
            send.cancel()
            self.gate.release()
            raise
        finally:
            watch.cancel()
        return self._relay(upstream, run_id, job_id, spec, request_chars, harness)

    def _stalled(self, run_id: str, job_id: str, spec: str, harness: bool) -> JSONResponse:
        self.ledger.record(run_id, job_id, spec, 0, 0, 504, True)
        message = f"The model sent nothing for {self._s.upstream_timeout_s:g}s, so the gateway cut the call. [gateway:upstream_timeout]"
        return error_response(STOP_STATUS if harness else 504, message)

    def _relay(
        self,
        upstream: httpx.Response,
        run_id: str,
        job_id: str,
        spec: str,
        request_chars: int,
        harness: bool,
    ) -> Response:
        headers = {k: v for k, v in upstream.headers.items() if k.lower() in _RETURN_HEADERS}
        streamed = "text/event-stream" in upstream.headers.get("content-type", "")
        reader = UsageReader(streamed)
        counted = upstream.status_code == 200

        async def body() -> AsyncIterator[bytes]:
            complete = False
            status = upstream.status_code
            chunks = upstream.aiter_raw()
            try:
                while True:
                    try:
                        chunk = await asyncio.wait_for(anext(chunks), self._s.upstream_timeout_s)
                    except StopAsyncIteration:
                        complete = True
                        return
                    except TimeoutError:
                        status = 504
                        log.warning("upstream went quiet during %s, cutting the call", job_id)
                        raise
                    if counted:
                        reader.feed(chunk)
                    yield chunk
            finally:
                # Nothing below may wait before the slot is freed, because this also runs when the client has gone.
                self.gate.release()
                if counted:
                    reader.finish()
                    input_tokens, output_tokens, estimated = reader.tokens(request_chars, complete)
                    if not complete and status == 200:
                        status = 499
                    # A cut call still spent the tokens it used, so it is counted, and marked as a guess.
                    self.ledger.record(
                        run_id, job_id, spec, input_tokens, output_tokens, status, estimated
                    )
                else:
                    self.ledger.record(run_id, job_id, spec, 0, 0, status, False)
                # Closing the upstream response is what aborts a generation the client no longer wants.
                with contextlib.suppress(BaseException):
                    await asyncio.shield(upstream.aclose())

        return StreamingResponse(body(), status_code=upstream.status_code, headers=headers)


async def _disconnected(request: Request) -> None:
    """Returns when the client has gone away."""
    while not await request.is_disconnected():
        await asyncio.sleep(0.25)

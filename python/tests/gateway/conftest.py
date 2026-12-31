import asyncio
import gzip
import json
import socket
from contextlib import asynccontextmanager

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from inference_gateway.app import create_app
from inference_gateway.config import Settings

KEY = "test-integration-key"


class Clock:
    """A clock the test moves by hand, so no window or reset depends on wall time."""

    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class Upstream:
    """A model server the gateway can be pointed at. `mode` picks how it answers the next call."""

    def __init__(self) -> None:
        self.mode = "json"
        self.compress = False
        self.usage: dict | None = {"input_tokens": 100, "output_tokens": 50}
        self.text = "hello"
        self.calls: list[dict] = []
        self.aborted = 0
        self.hold = asyncio.Event()
        self.hold.set()
        self.started = asyncio.Event()

    def app(self) -> FastAPI:
        app = FastAPI()

        async def answer(request: Request, which: str):
            body = await request.json()
            self.calls.append({"which": which, "body": body, "headers": dict(request.headers)})
            self.started.set()
            if self.mode == "stall":
                await asyncio.sleep(30)
            if self.mode == "stream" or self.mode == "stream-slow":
                return StreamingResponse(self._events(), media_type="text/event-stream")
            await self.hold.wait()
            message = {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": self.text}],
                "stop_reason": "end_turn",
            }
            if self.usage is not None:
                message["usage"] = self.usage
            if self.compress and "gzip" in request.headers.get("accept-encoding", ""):
                return Response(
                    gzip.compress(json.dumps(message).encode()),
                    media_type="application/json",
                    headers={"content-encoding": "gzip"},
                )
            return JSONResponse(message)

        @app.post("/llm/v1/messages")
        async def mock(request: Request):
            return await answer(request, "mock")

        @app.post("/ollama/v1/messages")
        async def ollama(request: Request):
            return await answer(request, "ollama")

        @app.post("/v1/messages")
        async def anthropic(request: Request):
            return await answer(request, "anthropic")

        return app

    async def _events(self):
        def event(kind: str, data: dict) -> bytes:
            return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode()

        try:
            yield event(
                "message_start",
                {"message": {"id": "m", "usage": {"input_tokens": 200, "output_tokens": 1}}},
            )
            yield event(
                "content_block_delta", {"delta": {"type": "text_delta", "text": "abcd" * 10}}
            )
            if self.mode == "stream-slow":
                await asyncio.sleep(30)
            yield event("message_delta", {"usage": {"output_tokens": 40}})
            yield event("message_stop", {})
        except asyncio.CancelledError:
            self.aborted += 1
            raise
        except GeneratorExit:
            self.aborted += 1
            raise


@asynccontextmanager
async def serve(app: FastAPI):
    """Runs an app on a free local port, because streaming and disconnects need a real socket."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="error",
            lifespan="on",
            timeout_graceful_shutdown=1,
        )
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def upstream() -> Upstream:
    return Upstream()


class Stack:
    def __init__(self, base: str, client: httpx.AsyncClient, up: Upstream, app: FastAPI) -> None:
        self.base, self.client, self.up, self.app = base, client, up, app

    @property
    def gateway(self):
        return self.app.state.gateway

    def admin(self, method: str, path: str, **kwargs):
        return self.client.request(method, path, headers={"X-Integration-Key": KEY}, **kwargs)

    async def allow(self, run: str = "run-1", job: str = "run-1-plan-1", tokens: int = 10_000):
        r = await self.admin(
            "PUT", f"/runs/{run}/allowance", json={"job_id": job, "tokens": tokens}
        )
        assert r.status_code == 200
        return r.json()

    def call(
        self,
        model: str = "mock/fixed",
        run: str = "run-1",
        job: str = "run-1-plan-1",
        stream: bool = False,
        harness: bool = False,
        headers: dict | None = None,
        **kw,
    ):
        headers = {"X-Job-Id": job, **(headers or {})}
        path = "/v1/messages"
        if harness:
            path = f"/run/{run}/v1/messages"
        else:
            headers["X-Run-Id"] = run
        body = {
            "model": model,
            "max_tokens": 100,
            "messages": [{"role": "user", "content": "hi"}],
            **({"stream": True} if stream else {}),
        }
        return self.client.post(path, json=body, headers=headers, **kw)


@asynccontextmanager
async def stack_of(tmp_path, up: Upstream, clock: Clock, **overrides):
    async with serve(up.app()) as up_url:
        settings = Settings(
            db_path=str(tmp_path / "gateway.db"),
            integration_key=KEY,
            tpm_limit=overrides.pop("tpm_limit", 100_000),
            max_concurrent=overrides.pop("max_concurrent", 1),
            queue_wait_s=overrides.pop("queue_wait_s", 5.0),
            upstream_timeout_s=overrides.pop("upstream_timeout_s", 5.0),
            models={},
            metrics_retention_days=overrides.pop("metrics_retention_days", 30),
        )
        env = {
            "SFCT_MOCK_LLM_URL": f"{up_url}/llm",
            "SFCT_OLLAMA_HOST": f"{up_url}/ollama",
            "SFCT_ANTHROPIC_API_URL": up_url,
            "ANTHROPIC_API_KEY": "sk-ant-real",
            **overrides,
        }
        app = create_app(settings, env, clock=clock)
        async with serve(app) as base:
            async with httpx.AsyncClient(base_url=base, timeout=20) as client:
                yield Stack(base, client, up, app)


@pytest.fixture
async def stack(tmp_path, upstream, clock):
    async with stack_of(tmp_path, upstream, clock) as s:
        yield s

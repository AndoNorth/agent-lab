import os
import re
import uuid
from dataclasses import dataclass, field

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

router = APIRouter(prefix="/llm")
admin_router = APIRouter(prefix="/_admin")

MODES = ("pass", "fail", "fixed")
_FEEDBACK = re.compile(r"Reviewer feedback:\s*(.+?)(?:\n\n|\Z)", re.DOTALL)


@dataclass
class LlmState:
    """Runtime settings of the mock LLM. `mode` is toggled through the admin endpoint."""

    mode: str = field(default_factory=lambda: os.environ.get("MOCK_LLM_MODE", "pass"))
    ollama_host: str = field(default_factory=lambda: os.environ.get("OLLAMA_HOST", "http://host.docker.internal:11434"))
    model: str = field(default_factory=lambda: os.environ.get("OLLAMA_MODEL", "gemma4:e2b"))
    # A cold model load takes about 15s and a warm reply about 1s.
    timeout_s: float = field(default_factory=lambda: float(os.environ.get("OLLAMA_TIMEOUT_S", "45")))
    transport: httpx.AsyncBaseTransport | None = None


class Message(BaseModel):
    role: str
    content: str


class MessagesRequest(BaseModel):
    """The part of the Anthropic Messages request this mock reads."""

    messages: list[Message]
    system: str | None = None
    max_tokens: int | None = None
    model: str | None = None


class ModeRequest(BaseModel):
    mode: str


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


def fixed_reply(prompt: str) -> str:
    """A canned answer that quotes the reviewer feedback, so reworked output differs without a model.

    The implement prompt is the one that asks for a unified diff, which tells the two steps apart.
    """
    match = _FEEDBACK.search(prompt)
    feedback = match.group(1).strip() if match else None
    if "unified diff" in prompt:
        note = f" ({feedback})" if feedback else ""
        return (
            f"Summary: Implements the change following the approved plan{note}.\n"
            "```diff\n--- a/src/app.py\n+++ b/src/app.py\n@@ -1,3 +1,4 @@\n"
            f"+# change{note}\n"
            "+def handler(): ...\n"
            "```"
        )
    steps = ["1. Read the affected code", "2. Make the change", "3. Add tests"]
    if feedback:
        steps.append(f"4. Address the feedback: {feedback}")
    return "## Plan\n" + "\n".join(steps) + "\n\nConfidence: 0.9"


def _message(model: str, text: str, input_tokens: int, output_tokens: int) -> dict:
    return {
        "id": f"msg_mock_{uuid.uuid4().hex[:16]}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


def _error(status: int, message: str) -> JSONResponse:
    kind = "api_error" if status >= 500 else "invalid_request_error"
    return JSONResponse(status_code=status, content={"type": "error", "error": {"type": kind, "message": message}})


async def _ollama(state: LlmState, body: MessagesRequest) -> JSONResponse:
    messages = [m.model_dump() for m in body.messages]
    if body.system:
        messages.insert(0, {"role": "system", "content": body.system})
    payload = {
        "model": body.model or state.model,
        "messages": messages,
        "stream": False,
        # Without this the Gemma models spend the whole token budget on hidden thinking and return nothing.
        "think": False,
    }
    if body.max_tokens:
        payload["options"] = {"num_predict": body.max_tokens}
    try:
        async with httpx.AsyncClient(timeout=state.timeout_s, transport=state.transport) as http:
            response = await http.post(f"{state.ollama_host.rstrip('/')}/api/chat", json=payload)
    except httpx.TimeoutException:
        return _error(504, "ollama timed out")
    except httpx.TransportError as err:
        return _error(502, f"cannot reach ollama at {state.ollama_host}: {err}")
    if not response.is_success:
        return _error(502, f"ollama answered {response.status_code}: {response.text[:200]}")
    data = response.json()
    text = (data.get("message") or {}).get("content", "")
    if not text.strip():
        return _error(502, "ollama returned empty text")
    return JSONResponse(
        _message(data.get("model", payload["model"]), text, data.get("prompt_eval_count", 0), data.get("eval_count", 0))
    )


@router.post("/v1/messages")
async def messages(body: MessagesRequest, request: Request):
    state: LlmState = request.app.state.llm
    if state.mode == "fail":
        return _error(500, "injected failure")
    if state.mode == "fixed":
        prompt = "\n\n".join(m.content for m in body.messages)
        text = fixed_reply(prompt)
        return JSONResponse(_message("mock-fixed", text, _tokens(prompt), _tokens(text)))
    return await _ollama(state, body)


@admin_router.get("/llm-mode")
def get_mode(request: Request):
    return {"mode": request.app.state.llm.mode, "modes": MODES}


@admin_router.post("/llm-mode")
def set_mode(body: ModeRequest, request: Request):
    if body.mode not in MODES:
        return JSONResponse(status_code=400, content={"error": f"mode must be one of {', '.join(MODES)}"})
    request.app.state.llm.mode = body.mode
    return {"mode": body.mode}

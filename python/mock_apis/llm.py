import os
import re
import uuid
from dataclasses import dataclass, field

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from mock_apis.chaos import inject

router = APIRouter(prefix="/llm")
admin_router = APIRouter(prefix="/_admin")

MODES = ("fail", "fixed")
_FEEDBACK = re.compile(r"Reviewer feedback:\s*(.+?)(?:\n\n|\Z)", re.DOTALL)


@dataclass
class LlmState:
    """Runtime settings of the mock LLM. `mode` is toggled through the admin endpoint."""

    mode: str = field(default_factory=lambda: os.environ.get("MOCK_LLM_MODE", "fixed"))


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
    """A canned plan that quotes the reviewer feedback, so a reworked plan differs without a model."""
    match = _FEEDBACK.search(prompt)
    feedback = match.group(1).strip() if match else None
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


@router.post("/v1/messages")
async def messages(body: MessagesRequest, request: Request):
    injected = await inject(request, "llm")
    if injected is not None:
        return injected
    state: LlmState = request.app.state.llm
    if state.mode == "fail":
        return _error(500, "injected failure")
    prompt = "\n\n".join(m.content for m in body.messages)
    text = fixed_reply(prompt)
    return JSONResponse(_message(body.model or "mock-fixed", text, _tokens(prompt), _tokens(text)))


@admin_router.get("/llm-mode")
def get_mode(request: Request):
    return {"mode": request.app.state.llm.mode, "modes": MODES}


@admin_router.post("/llm-mode")
def set_mode(body: ModeRequest, request: Request):
    if body.mode not in MODES:
        return JSONResponse(status_code=400, content={"error": f"mode must be one of {', '.join(MODES)}"})
    request.app.state.llm.mode = body.mode
    return {"mode": body.mode}

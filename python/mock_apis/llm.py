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

# `fixed` answers every call with a plan, except for a ticket labelled `sim:ambiguous`, which asks first.
# `ask` asks whenever the prompt allows it, so the round cap is what forces a plan, and `ask-always` asks
# even when told not to, like a model that ignores the protocol.
MODES = ("fail", "fixed", "ask", "ask-always")
SCENARIO_HEADER = "x-sim-scenario"
_FEEDBACK = re.compile(r"Reviewer feedback:\s*(.+?)(?:\n\n|\Z)", re.DOTALL)
_ANSWER = re.compile(r"^A: (.+)$", re.MULTILINE)
# The sentences int-llm-plan puts in the prompt, which the mock reads in place of a model's understanding.
_NO_QUESTIONS = "Do not ask any questions"
QUESTIONS = [
    "QUESTIONS",
    "1. Which part of checkout fails: the payment, the address or the confirmation?",
    "2. How often does it fail, and what error does the customer see?",
    "3. May the failed step be retried automatically?",
]
FOLLOW_UP = [
    "QUESTIONS",
    "1. Which payment provider and which environment does it fail on?",
    "2. Is there a log line or a request id I should look for?",
]


@dataclass
class LlmState:
    """Runtime settings of the mock LLM. `mode` is toggled through the admin endpoint."""

    mode: str = field(default_factory=lambda: os.environ.get("AIATM_MOCK_LLM_MODE", "fixed"))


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
    """A canned plan that quotes the reviewer feedback and the answers, so a reworked plan differs without a model."""
    match = _FEEDBACK.search(prompt)
    feedback = match.group(1).strip() if match else None
    answers = _ANSWER.findall(prompt)
    steps = ["1. Read the affected code", "2. Make the change", "3. Add tests"]
    if feedback:
        steps.append(f"{len(steps) + 1}. Address the feedback: {feedback}")
    if answers:
        steps.append(
            f"{len(steps) + 1}. Follow the answers given: {'; '.join(a.strip() for a in answers)}"
        )
    if _NO_QUESTIONS in prompt:
        steps.append(
            f"{len(steps) + 1}. Assumption: the open points are settled as the ticket reads"
        )
    return "## Plan\n" + "\n".join(steps) + "\n\nConfidence: 0.9"


def reply(prompt: str, mode: str, scenario: str | None) -> str:
    """The canned plan, or the questions a model that follows the protocol would ask instead."""
    answered = bool(_ANSWER.search(prompt))
    allowed = _NO_QUESTIONS not in prompt
    asks = (
        (mode == "fixed" and scenario == "ambiguous" and not answered and allowed)
        or (mode == "ask" and allowed)
        or mode == "ask-always"
    )
    return "\n".join(FOLLOW_UP if answered else QUESTIONS) if asks else fixed_reply(prompt)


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
    return JSONResponse(
        status_code=status, content={"type": "error", "error": {"type": kind, "message": message}}
    )


@router.post("/v1/messages")
async def messages(body: MessagesRequest, request: Request):
    injected = await inject(request, "llm")
    if injected is not None:
        return injected
    state: LlmState = request.app.state.llm
    if state.mode == "fail":
        return _error(500, "injected failure")
    prompt = "\n\n".join(m.content for m in body.messages)
    text = reply(prompt, state.mode, request.headers.get(SCENARIO_HEADER))
    return JSONResponse(_message(body.model or "mock-fixed", text, _tokens(prompt), _tokens(text)))


@admin_router.get("/llm-mode")
def get_mode(request: Request):
    return {"mode": request.app.state.llm.mode, "modes": MODES}


@admin_router.post("/llm-mode")
def set_mode(body: ModeRequest, request: Request):
    if body.mode not in MODES:
        return JSONResponse(
            status_code=400, content={"error": f"mode must be one of {', '.join(MODES)}"}
        )
    request.app.state.llm.mode = body.mode
    return {"mode": body.mode}

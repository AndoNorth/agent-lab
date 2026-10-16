import asyncio
from dataclasses import dataclass, field

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

TARGETS = ("llm", "tracker", "codehost")
MODES = ("429", "403_rate_limit", "500", "503", "timeout")


class Rule(BaseModel):
    """Fail the next `count` calls to `target`, or every call until cleared."""

    target: str
    mode: str
    count: int | None = None
    until_cleared: bool = False


class LatencyRequest(BaseModel):
    target: str | None = None
    ms: int = 0
    reset: bool = False


@dataclass
class Chaos:
    """Failure rules and latency per target, applied inside the mock so an injected error travels the real path."""

    rules: list[Rule] = field(default_factory=list)
    latency_ms: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TARGETS, 0))
    # Longer than the 10s timeout of the n8n HTTP nodes, so the integration workflow answers 504 itself.
    timeout_hold_s: float = 12.0

    def take(self, target: str) -> Rule | None:
        for rule in self.rules:
            if rule.target != target:
                continue
            if rule.count is not None and not rule.until_cleared:
                rule.count -= 1
                if rule.count <= 0:
                    self.rules.remove(rule)
            return rule
        return None

    def clear(self) -> None:
        self.rules.clear()

    def reset(self) -> None:
        self.clear()
        self.latency_ms = dict.fromkeys(TARGETS, 0)


def failure_response(target: str, mode: str) -> JSONResponse:
    """An error shaped like the real service: Anthropic's body for the model, GitHub's for the rest."""
    status = {"429": 429, "403_rate_limit": 403, "500": 500, "503": 503, "timeout": 504}[mode]
    if target == "llm":
        kind = {
            429: "rate_limit_error",
            500: "api_error",
            503: "overloaded_error",
            504: "api_error",
        }.get(status, "api_error")
        body = {"type": "error", "error": {"type": kind, "message": f"injected {mode}"}}
    elif mode == "403_rate_limit":
        # GitHub's secondary limit: a 403 with this message and no retry-after.
        body = {
            "message": "You have exceeded a secondary rate limit. Please wait a few minutes before you try again."
        }
    elif mode == "429":
        body = {"message": "API rate limit exceeded"}
    else:
        body = {"message": f"injected {mode}"}
    headers = {"retry-after": "2"} if mode == "429" else {}
    return JSONResponse(status_code=status, content=body, headers=headers)


async def inject(request: Request, target: str) -> JSONResponse | None:
    """Sleeps for the target's latency, then returns the failure response a rule asks for, or None."""
    chaos: Chaos = request.app.state.chaos
    if chaos.latency_ms[target]:
        await asyncio.sleep(chaos.latency_ms[target] / 1000)
    rule = chaos.take(target)
    if rule is None:
        return None
    if rule.mode == "timeout":
        await asyncio.sleep(chaos.timeout_hold_s)
    return failure_response(target, rule.mode)

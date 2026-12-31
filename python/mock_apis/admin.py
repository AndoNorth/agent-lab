from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from mock_apis.chaos import MODES, TARGETS, LatencyRequest, Rule

router = APIRouter(prefix="/_admin")


@router.post("/reset")
def reset(request: Request):
    db = request.app.state.db
    db.reset()
    request.app.state.chaos.reset()
    request.app.state.new_mr_pipeline = None
    request.app.state.gh_checks = {}
    request.app.state.gh_checks_forbidden = False
    request.app.state.gh_actions = {}
    request.app.state.gh_actions_forbidden = False
    request.app.state.gl_jobs = {}
    return {"status": "reset", "tickets": db.count(), "issues": db.count_issues()}


@router.get("/config")
def config(request: Request):
    chaos = request.app.state.chaos
    return {
        "tickets": request.app.state.db.count(),
        "issues": request.app.state.db.count_issues(),
        "failures": [rule.model_dump() for rule in chaos.rules],
        "latency_ms": chaos.latency_ms,
    }


@router.post("/failures")
def failures(request: Request, body: dict):
    chaos = request.app.state.chaos
    if body.get("clear"):
        chaos.clear()
        return {"failures": []}
    rule = Rule.model_validate(body)
    if rule.target not in TARGETS or rule.mode not in MODES:
        return JSONResponse(
            status_code=400,
            content={"error": f"target is one of {TARGETS} and mode one of {MODES}"},
        )
    chaos.rules.append(rule)
    return {"failures": [r.model_dump() for r in chaos.rules]}


@router.post("/latency")
def latency(request: Request, body: LatencyRequest):
    chaos = request.app.state.chaos
    if body.reset:
        chaos.latency_ms = dict.fromkeys(TARGETS, 0)
    elif body.target in TARGETS and body.ms >= 0:
        chaos.latency_ms[body.target] = body.ms
    else:
        return JSONResponse(
            status_code=400, content={"error": f"target is one of {TARGETS} and ms is not negative"}
        )
    return {"latency_ms": chaos.latency_ms}

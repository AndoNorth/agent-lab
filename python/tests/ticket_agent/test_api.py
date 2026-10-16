import pytest
from fastapi.testclient import TestClient

from ticket_agent.api import create_app
from ticket_agent.budget import new_budget
from ticket_agent.models import RunState, RunSummary, RunView
from ticket_agent.config import Settings
from ticket_agent.service import HarnessRefused, InvalidRequest, InvalidState, RunnerUnavailable, TicketBusy, WorkerUnavailable

KEY = "test-key"
HEADERS = {"X-Integration-Key": KEY}


class FakeService:
    def __init__(self) -> None:
        self.started: list[tuple[str, str]] = []
        self.views: dict[str, RunView] = {}
        self.unavailable = False
        self.state: str | None = None
        self.acted: list[tuple[str, str, dict | None]] = []

    async def start(self, ticket_id: str, preset: str) -> str:
        if ticket_id == "bad":
            raise InvalidRequest("invalid ticket_id")
        if ticket_id == "busy":
            raise TicketBusy("run-busy-bbbbbbbb")
        if ticket_id == "refused":
            raise HarnessRefused("CLAUDE_CODE_OAUTH_TOKEN is set")
        self.started.append((ticket_id, preset))
        return "run-HOOK-102-aaaaaaaa"

    async def get(self, run_id: str):
        if self.unavailable:
            raise WorkerUnavailable()
        return self.views.get(run_id)

    async def act(self, run_id: str, action: str, payload: dict | None):
        if action not in ("answer", "approve_plan", "reject_plan", "approve_mr", "request_changes", "cancel"):
            raise InvalidRequest("unknown_action")
        if self.unavailable:
            raise WorkerUnavailable()
        if run_id not in self.views:
            return None
        if self.state:
            raise InvalidState(self.state)
        self.acted.append((run_id, action, payload))
        return {"state": "RUNNING"}

    async def trace(self, run_id: str, step: str, iteration: int):
        if self.unavailable:
            raise RunnerUnavailable()
        if run_id not in self.views or step != "implement":
            return None
        return [{"seq": 1, "kind": "tool_call", "tool": "Read", "summary": "Read a.py"}]

    async def list(self):
        return [RunSummary("run-HOOK-102-aaaaaaaa", "HOOK-102", "HOOK-102", "Sign payloads", RunState.RUNNING, None, 0, 200_000, 0.0, None, None)]


@pytest.fixture
def service() -> FakeService:
    return FakeService()


@pytest.fixture
def client(service) -> TestClient:
    app = create_app()
    app.state.service = service
    app.state.key = KEY
    app.state.settings = Settings.from_env()
    return TestClient(app)


def test_health_needs_no_key(client):
    assert client.get("/healthz").json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {"X-Integration-Key": "wrong"}, {"X-Integration-Key": ""}])
def test_runs_require_the_integration_key(client, headers):
    assert client.get("/runs", headers=headers).status_code == 403
    assert client.post("/runs", json={"ticket_id": "HOOK-102", "budget_preset": "200k"}, headers=headers).status_code == 403


def test_start_returns_202_and_the_run_id(client, service):
    response = client.post("/runs", json={"ticket_id": "HOOK-102", "budget_preset": "200k"}, headers=HEADERS)

    assert response.status_code == 202
    assert response.json() == {"run_id": "run-HOOK-102-aaaaaaaa"}
    assert service.started == [("HOOK-102", "200k")]


def test_start_validation_returns_400(client):
    response = client.post("/runs", json={"ticket_id": "bad", "budget_preset": "200k"}, headers=HEADERS)

    assert response.status_code == 400
    assert response.json() == {"error": "invalid ticket_id"}


def test_start_on_a_busy_ticket_is_a_409_naming_the_running_run(client):
    response = client.post("/runs", json={"ticket_id": "busy", "budget_preset": "200k"}, headers=HEADERS)

    assert response.status_code == 409
    assert response.json() == {"error": "ticket_busy", "run_id": "run-busy-bbbbbbbb"}


def test_config_reports_the_harness_and_models(client, monkeypatch):
    client.app.state.settings = Settings.from_env()

    response = client.get("/config", headers=HEADERS)

    assert response.status_code == 200
    assert set(response.json()) == {"harness", "model_plan", "model_implement"}
    assert client.get("/config").status_code == 403


def test_start_with_a_missing_field_is_a_400(client):
    response = client.post("/runs", json={"ticket_id": "HOOK-102"}, headers=HEADERS)

    assert response.status_code == 400
    assert "error" in response.json()


def test_get_run_returns_the_view(client, service):
    service.views["run-HOOK-102-aaaaaaaa"] = RunView("run-HOOK-102-aaaaaaaa", RunState.RUNNING, new_budget("200k"))

    response = client.get("/runs/run-HOOK-102-aaaaaaaa", headers=HEADERS)

    body = response.json()
    assert response.status_code == 200
    assert body["state"] == "RUNNING"
    assert body["budget"]["phases"]["plan"]["allowance"] == 20_000
    assert body["steps"] == []


def test_unknown_run_is_404(client):
    response = client.get("/runs/run-NOPE-1-aaaaaaaa", headers=HEADERS)

    assert response.status_code == 404
    assert response.json() == {"error": "not_found"}


def test_worker_down_returns_503(client, service):
    service.unavailable = True

    response = client.get("/runs/run-HOOK-102-aaaaaaaa", headers=HEADERS)

    assert response.status_code == 503
    assert response.json() == {"error": "worker_unavailable"}


def test_list_returns_summaries(client):
    response = client.get("/runs", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()[0]["ticket_id"] == "HOOK-102"


RUN = "run-HOOK-102-aaaaaaaa"


@pytest.fixture
def waiting(service) -> FakeService:
    service.views[RUN] = RunView(RUN, RunState.AWAITING_PLAN_APPROVAL, new_budget("200k"))
    return service


def test_act_returns_202_and_the_new_state(client, waiting):
    response = client.post(f"/runs/{RUN}/actions/approve_plan", headers=HEADERS)

    assert response.status_code == 202
    assert response.json() == {"state": "RUNNING"}
    assert waiting.acted == [(RUN, "approve_plan", None)]


def test_act_passes_the_feedback_payload_through(client, waiting):
    response = client.post(f"/runs/{RUN}/actions/reject_plan", json={"feedback": "too vague"}, headers=HEADERS)

    assert response.status_code == 202
    assert waiting.acted == [(RUN, "reject_plan", {"feedback": "too vague"})]


def test_answer_passes_the_answers_through(client, waiting):
    body = {"answers": [{"id": "q1", "text": "card"}, {"id": "q2", "text": "usd"}]}

    response = client.post(f"/runs/{RUN}/actions/answer", json=body, headers=HEADERS)

    assert response.status_code == 202
    assert waiting.acted == [(RUN, "answer", body)]


def test_act_in_the_wrong_state_is_a_409_with_the_state(client, waiting):
    waiting.state = "AWAITING_PLAN_APPROVAL"

    response = client.post(f"/runs/{RUN}/actions/approve_mr", headers=HEADERS)

    assert response.status_code == 409
    assert response.json() == {"error": "invalid_state", "state": "AWAITING_PLAN_APPROVAL"}
    assert waiting.acted == []


def test_act_on_an_unknown_run_is_404(client, service):
    response = client.post(f"/runs/{RUN}/actions/approve_plan", headers=HEADERS)

    assert response.status_code == 404
    assert response.json() == {"error": "not_found"}


@pytest.mark.parametrize("action", ["pause", "resume", "extend_budget", "nope"])
def test_act_rejects_actions_this_slice_does_not_register(client, waiting, action):
    response = client.post(f"/runs/{RUN}/actions/{action}", headers=HEADERS)

    assert response.status_code == 400
    assert response.json() == {"error": "unknown_action"}


def test_act_with_the_worker_down_is_503(client, waiting):
    waiting.unavailable = True

    response = client.post(f"/runs/{RUN}/actions/approve_plan", headers=HEADERS)

    assert response.status_code == 503
    assert response.json() == {"error": "worker_unavailable"}


@pytest.mark.parametrize("headers", [{}, {"X-Integration-Key": "wrong"}, {"X-Integration-Key": ""}])
def test_act_requires_the_integration_key(client, waiting, headers):
    assert client.post(f"/runs/{RUN}/actions/approve_plan", headers=headers).status_code == 403
    assert waiting.acted == []


def test_a_refused_harness_is_a_409_with_the_reason(client):
    response = client.post("/runs", json={"ticket_id": "refused", "budget_preset": "200k"}, headers=HEADERS)

    assert response.status_code == 409
    assert response.json() == {"error": "harness_refused", "message": "CLAUDE_CODE_OAUTH_TOKEN is set"}


def test_cancel_is_a_registered_action(client, waiting):
    assert client.post(f"/runs/{RUN}/actions/cancel", headers=HEADERS).status_code == 202


def test_trace_is_served_for_a_step(client, service):
    service.views[RUN] = RunView(RUN, RunState.RUNNING, new_budget("200k"))

    response = client.get(f"/runs/{RUN}/trace?step=implement&iteration=1", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["entries"][0]["tool"] == "Read"


def test_trace_of_an_unknown_run_or_step_is_404(client, service):
    service.views[RUN] = RunView(RUN, RunState.RUNNING, new_budget("200k"))

    assert client.get("/runs/run-NOPE-1-aaaaaaaa/trace", headers=HEADERS).status_code == 404
    assert client.get(f"/runs/{RUN}/trace?step=plan", headers=HEADERS).status_code == 404


def test_trace_with_the_runner_down_is_503(client, service):
    service.unavailable = True

    response = client.get(f"/runs/{RUN}/trace", headers=HEADERS)

    assert response.status_code == 503
    assert response.json() == {"error": "runner_unavailable"}


def test_trace_needs_the_key(client):
    assert client.get(f"/runs/{RUN}/trace").status_code == 403

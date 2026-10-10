import pytest
from fastapi.testclient import TestClient

from ticket_agent.api import create_app
from ticket_agent.budget import new_budget
from ticket_agent.models import RunState, RunSummary, RunView
from ticket_agent.service import InvalidRequest, WorkerUnavailable

KEY = "test-key"
HEADERS = {"X-Integration-Key": KEY}


class FakeService:
    def __init__(self) -> None:
        self.started: list[tuple[str, str]] = []
        self.views: dict[str, RunView] = {}
        self.unavailable = False

    async def start(self, ticket_key: str, preset: str) -> str:
        if ticket_key == "bad":
            raise InvalidRequest("invalid ticket_key")
        self.started.append((ticket_key, preset))
        return "run-HOOK-102-aaaaaaaa"

    async def get(self, run_id: str):
        if self.unavailable:
            raise WorkerUnavailable()
        return self.views.get(run_id)

    async def list(self):
        return [RunSummary("run-HOOK-102-aaaaaaaa", "HOOK-102", "Sign payloads", RunState.RUNNING, None, 0, 50_000, 0.0, None, None)]


@pytest.fixture
def service() -> FakeService:
    return FakeService()


@pytest.fixture
def client(service) -> TestClient:
    app = create_app()
    app.state.service = service
    app.state.key = KEY
    return TestClient(app)


def test_health_needs_no_key(client):
    assert client.get("/healthz").json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {"X-Integration-Key": "wrong"}, {"X-Integration-Key": ""}])
def test_runs_require_the_integration_key(client, headers):
    assert client.get("/runs", headers=headers).status_code == 403
    assert client.post("/runs", json={"ticket_key": "HOOK-102", "budget_preset": "50k"}, headers=headers).status_code == 403


def test_start_returns_202_and_the_run_id(client, service):
    response = client.post("/runs", json={"ticket_key": "HOOK-102", "budget_preset": "50k"}, headers=HEADERS)

    assert response.status_code == 202
    assert response.json() == {"run_id": "run-HOOK-102-aaaaaaaa"}
    assert service.started == [("HOOK-102", "50k")]


def test_start_validation_returns_400(client):
    response = client.post("/runs", json={"ticket_key": "bad", "budget_preset": "50k"}, headers=HEADERS)

    assert response.status_code == 400
    assert response.json() == {"error": "invalid ticket_key"}


def test_start_with_a_missing_field_is_a_400(client):
    response = client.post("/runs", json={"ticket_key": "HOOK-102"}, headers=HEADERS)

    assert response.status_code == 400
    assert "error" in response.json()


def test_get_run_returns_the_view(client, service):
    service.views["run-HOOK-102-aaaaaaaa"] = RunView("run-HOOK-102-aaaaaaaa", RunState.RUNNING, new_budget("50k"))

    response = client.get("/runs/run-HOOK-102-aaaaaaaa", headers=HEADERS)

    body = response.json()
    assert response.status_code == 200
    assert body["state"] == "RUNNING"
    assert body["budget"]["phases"]["plan"]["allowance"] == 10_000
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
    assert response.json()[0]["ticket_key"] == "HOOK-102"

import json
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from n8n_integration.testing import FakeGateway, FakeRunner
from ticket_agent.api import create_app
from ticket_agent.budget import PRESETS, new_budget
from ticket_agent.config import Settings
from ticket_agent.metrics import MetricsStore
from ticket_agent.models import ACTIONS, RunState, RunSummary, RunView, Step, StepRow, StepStatus
from ticket_agent.service import (
    HarnessRefused,
    InvalidRequest,
    InvalidState,
    RateLimited,
    ResumeLocked,
    RunnerUnavailable,
    TicketBusy,
    TicketRefused,
    WorkerUnavailable,
)

KEY = "test-key"
HEADERS = {"X-Integration-Key": KEY}


class FakeService:
    def __init__(self) -> None:
        self.started: list[tuple] = []
        self.secrets = None
        self.views: dict[str, RunView] = {}
        self.unavailable = False
        self.state: str | None = None
        self.locked = False
        self.acted: list[tuple[str, str, dict | None]] = []
        self.targeting: tuple | None = None

    async def start(
        self,
        ticket_id: str,
        preset: str,
        secret_handle=None,
        claude_model=None,
        target=None,
        workdir=None,
        claude_effort=None,
        owner=None,
        pipeline=None,
        spec_template=None,
        auto_spec=False,
    ) -> str:
        self.targeting = (target, workdir)
        self.speccing = (spec_template, auto_spec)
        self.owner = owner
        if secret_handle is not None and self.secrets.expires_in(secret_handle) is None:
            raise InvalidRequest("invalid secret_handle")
        if ticket_id == "bad":
            raise InvalidRequest("invalid ticket_id")
        if ticket_id == "busy":
            raise TicketBusy("run-busy-bbbbbbbb")
        if ticket_id == "stranger":
            raise TicketRefused("Opened by a-stranger, who is not the repository owner.")
        if ticket_id == "capped":
            raise RateLimited(
                "rate_cap", {"error": "rate_cap", "used": 5, "cap": 5, "retry_after_s": 120}
            )
        if ticket_id == "limited":
            raise RateLimited(
                "llm_limit",
                {
                    "error": "llm_limit",
                    "used": 700,
                    "cap": 600,
                    "retry_after_s": 30,
                    "blocked_until": "2030-01-01T00:00:00+00:00",
                },
            )
        if ticket_id == "offline":
            raise WorkerUnavailable()
        if ticket_id == "refused":
            raise HarnessRefused("CLAUDE_CODE_OAUTH_TOKEN is set")
        self.started.append((ticket_id, preset, secret_handle, claude_model))
        return "run-HOOK-102-aaaaaaaa"

    async def get(self, run_id: str):
        if self.unavailable:
            raise WorkerUnavailable()
        return self.views.get(run_id)

    async def act(self, run_id: str, action: str, payload: dict | None):
        if action not in ACTIONS:
            raise InvalidRequest("unknown_action")
        if action == "resume" and self.locked:
            raise ResumeLocked("2030-01-01T00:00:00+00:00")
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

    async def artifacts(self, run_id: str):
        if self.unavailable:
            raise RunnerUnavailable()
        return [{"name": "spec.md", "current": 1, "versions": []}] if run_id in self.views else None

    async def artifact(self, run_id: str, name: str, version: int | None):
        if self.unavailable:
            raise RunnerUnavailable()
        if run_id not in self.views or name != "spec.md":
            return None
        return {"name": name, "version": version or 1, "content": "# Spec"}

    async def rate(self, fresh: bool = False):
        return {
            "used": 2,
            "cap": 5,
            "window_s": 3600,
            "resets_in_s": 1200,
            "llm_blocked_until": None,
            "window_tokens": 10,
            "tpm_limit": 600_000,
        }

    async def active(self) -> int:
        return 3

    async def list(self):
        return [
            RunSummary(
                "run-HOOK-102-aaaaaaaa",
                "HOOK-102",
                "HOOK-102",
                "Sign payloads",
                RunState.RUNNING,
                None,
                0,
                200_000,
                0.0,
                None,
                None,
            )
        ]


@pytest.fixture
def service() -> FakeService:
    return FakeService()


@pytest.fixture
def client(service) -> TestClient:
    app = create_app()
    app.state.service = service
    service.secrets = app.state.secrets
    app.state.key = KEY
    app.state.settings = Settings.from_env()
    return TestClient(app)


def test_health_needs_no_key_and_names_the_engine_version(client, monkeypatch):
    monkeypatch.setenv("SFCT_ENGINE_VERSION", "1.2.3")
    assert client.get("/healthz").json() == {"status": "ok", "engine_version": "1.2.3"}


@pytest.mark.parametrize("headers", [{}, {"X-Integration-Key": "wrong"}, {"X-Integration-Key": ""}])
def test_runs_require_the_integration_key(client, headers):
    assert client.get("/runs", headers=headers).status_code == 403
    assert (
        client.post(
            "/runs", json={"ticket_id": "HOOK-102", "budget_preset": "200k"}, headers=headers
        ).status_code
        == 403
    )


def test_start_returns_202_and_the_run_id(client, service):
    response = client.post(
        "/runs", json={"ticket_id": "HOOK-102", "budget_preset": "200k"}, headers=HEADERS
    )

    assert response.status_code == 202
    assert response.json() == {"run_id": "run-HOOK-102-aaaaaaaa"}
    assert service.started == [("HOOK-102", "200k", None, None)]


def test_start_passes_the_target_and_workdir_to_the_service(client, service):
    response = client.post(
        "/runs",
        json={
            "ticket_id": "HOOK-102",
            "budget_preset": "200k",
            "target": "syntrix-code",
            "workdir": "ui",
        },
        headers=HEADERS,
    )

    assert response.status_code == 202
    assert service.targeting == ("syntrix-code", "ui")


def test_start_passes_the_spec_template_and_auto_mode_to_the_service(client, service):
    """Interactive speccing piece 4: the Start page picks a template and may turn auto mode on."""
    response = client.post(
        "/runs",
        json={
            "ticket_id": "HOOK-102",
            "budget_preset": "200k",
            "spec_template": "superpowers",
            "auto_spec": True,
        },
        headers=HEADERS,
    )

    assert response.status_code == 202
    assert service.speccing == ("superpowers", True)


def test_targets_lists_what_the_start_page_offers(client, service):
    service.targets = lambda: {"default": "sandbox", "targets": [{"id": "sandbox"}]}

    response = client.get("/targets", headers=HEADERS)

    assert response.status_code == 200
    assert response.json() == {"default": "sandbox", "targets": [{"id": "sandbox"}]}


def test_start_validation_returns_400(client):
    response = client.post(
        "/runs", json={"ticket_id": "bad", "budget_preset": "200k"}, headers=HEADERS
    )

    assert response.status_code == 400
    assert response.json() == {"error": "invalid ticket_id"}


def test_start_on_a_busy_ticket_is_a_409_naming_the_running_run(client):
    response = client.post(
        "/runs", json={"ticket_id": "busy", "budget_preset": "200k"}, headers=HEADERS
    )

    assert response.status_code == 409
    assert response.json() == {"error": "ticket_busy", "run_id": "run-busy-bbbbbbbb"}


def test_config_reports_the_harness_models_and_engine_version(client, monkeypatch):
    monkeypatch.setenv("SFCT_ENGINE_VERSION", "1.2.3")
    client.app.state.settings = Settings.from_env()

    response = client.get("/config", headers=HEADERS)

    assert response.status_code == 200
    assert set(response.json()) == {"engine_version", "harness", "model_plan", "model_implement"}
    assert response.json()["engine_version"] == "1.2.3"
    assert client.get("/config").status_code == 403


def test_start_with_a_missing_field_is_a_400(client):
    response = client.post("/runs", json={"ticket_id": "HOOK-102"}, headers=HEADERS)

    assert response.status_code == 400
    assert "error" in response.json()


def test_get_run_returns_the_view(client, service):
    service.views["run-HOOK-102-aaaaaaaa"] = RunView(
        "run-HOOK-102-aaaaaaaa", RunState.RUNNING, new_budget("200k")
    )

    response = client.get("/runs/run-HOOK-102-aaaaaaaa", headers=HEADERS)

    body = response.json()
    assert response.status_code == 200
    assert body["state"] == "RUNNING"
    assert body["budget"]["phases"]["plan"]["allowance"] == PRESETS["200k"][0]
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
    response = client.post(
        f"/runs/{RUN}/actions/reject_plan", json={"feedback": "too vague"}, headers=HEADERS
    )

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


@pytest.mark.parametrize("action", ["explode", "nope"])
def test_act_rejects_unknown_actions(client, waiting, action):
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
    response = client.post(
        "/runs", json={"ticket_id": "refused", "budget_preset": "200k"}, headers=HEADERS
    )

    assert response.status_code == 409
    assert response.json() == {
        "error": "harness_refused",
        "message": "CLAUDE_CODE_OAUTH_TOKEN is set",
    }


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


def test_a_wrong_key_is_a_403_with_the_error_body(client):
    response = client.get("/runs", headers={"X-Integration-Key": "wrong"})

    assert response.status_code == 403
    assert response.json() == {"error": "forbidden"}


@pytest.mark.parametrize(("ticket_id", "error"), [("capped", "rate_cap"), ("limited", "llm_limit")])
def test_a_start_over_a_cap_is_a_429_with_the_numbers_and_a_retry_after(client, ticket_id, error):
    response = client.post(
        "/runs", headers=HEADERS, json={"ticket_id": ticket_id, "budget_preset": "200k"}
    )

    assert response.status_code == 429
    assert response.json()["error"] == error
    assert {"used", "cap", "retry_after_s"} <= response.json().keys()
    assert response.headers["retry-after"] == str(response.json()["retry_after_s"])


def test_a_start_with_the_worker_offline_is_a_503(client):
    response = client.post(
        "/runs", headers=HEADERS, json={"ticket_id": "offline", "budget_preset": "200k"}
    )

    assert (response.status_code, response.json()) == (503, {"error": "worker_unavailable"})


@pytest.mark.parametrize("action", ["pause", "resume", "extend_budget"])
def test_the_guardrail_actions_are_registered(client, waiting, action):
    assert client.post(f"/runs/{RUN}/actions/{action}", headers=HEADERS).status_code == 202


def test_restart_is_a_registered_action_that_takes_no_payload(client, waiting):
    response = client.post(f"/runs/{RUN}/actions/restart", headers=HEADERS)

    assert response.status_code == 202
    assert waiting.acted == [(RUN, "restart", None)]


def test_a_restart_outside_failed_is_a_409_with_the_state(client, waiting):
    waiting.state = "AWAITING_MR_REVIEW"

    response = client.post(f"/runs/{RUN}/actions/restart", headers=HEADERS)

    assert response.status_code == 409
    assert response.json() == {"error": "invalid_state", "state": "AWAITING_MR_REVIEW"}


def test_a_locked_resume_is_a_409_with_when_it_unlocks(client, waiting):
    waiting.locked = True

    response = client.post(f"/runs/{RUN}/actions/resume", headers=HEADERS)

    assert response.status_code == 409
    assert response.json() == {
        "error": "rate_limited",
        "state": "PAUSED",
        "resume_after": "2030-01-01T00:00:00+00:00",
    }


def test_an_oversized_or_non_object_payload_is_a_400(client, waiting):
    big = client.post(
        f"/runs/{RUN}/actions/request_changes", headers=HEADERS, json={"feedback": "x" * 30_000}
    )
    not_object = client.post(f"/runs/{RUN}/actions/request_changes", headers=HEADERS, json=["x"])

    assert big.status_code == 400 and big.json() == {"error": "invalid_payload"}
    assert not_object.status_code == 400


def test_rate_and_active_runs_are_served_and_need_the_key(client):
    assert client.get("/rate", headers=HEADERS).json()["used"] == 2
    assert client.get("/runs/active", headers=HEADERS).json() == {"active": 3}
    assert client.get("/rate").status_code == 403
    assert client.get("/runs/active").status_code == 403


SECRET = "sk-ant-oat01-test"


def test_post_secrets_requires_the_integration_key(client):
    assert client.post("/secrets", json={"value": SECRET}).status_code == 403
    assert client.post("/secrets/x/redeem").status_code == 403
    created = client.post("/secrets", json={"value": SECRET}, headers=HEADERS)
    assert created.status_code == 201
    assert set(created.json()) == {"handle", "expires_in_s"}
    assert SECRET not in created.text


def test_redeem_endpoint_is_single_use(client):
    handle = client.post("/secrets", json={"value": SECRET}, headers=HEADERS).json()["handle"]
    first = client.post(f"/secrets/{handle}/redeem", headers=HEADERS)
    assert first.status_code == 200
    assert first.json() == {"value": SECRET}
    second = client.post(f"/secrets/{handle}/redeem", headers=HEADERS)
    assert second.status_code == 404
    assert second.json() == {"error": "not_found"}


def test_secret_status_shows_uses_left_and_never_the_value(client):
    handle = client.post("/secrets", json={"value": SECRET, "uses": 3}, headers=HEADERS).json()[
        "handle"
    ]
    assert client.get(f"/secrets/{handle}").status_code == 403
    client.post(f"/secrets/{handle}/redeem", headers=HEADERS)
    status = client.get(f"/secrets/{handle}", headers=HEADERS)
    assert status.status_code == 200
    assert set(status.json()) == {"uses_left", "expires_in_s"}
    assert status.json()["uses_left"] == 2
    assert SECRET not in status.text
    assert client.get("/secrets/nope", headers=HEADERS).status_code == 404


def test_start_run_with_a_spent_handle_is_rejected_400(client):
    handle = client.post("/secrets", json={"value": SECRET}, headers=HEADERS).json()["handle"]
    client.post(f"/secrets/{handle}/redeem", headers=HEADERS)
    response = client.post(
        "/runs",
        json={"ticket_id": "HOOK-102", "budget_preset": "200k", "secret_handle": handle},
        headers=HEADERS,
    )
    assert response.status_code == 400
    assert response.json() == {"error": "invalid secret_handle"}


def test_secret_value_is_absent_from_the_start_response_and_logs(client, service, caplog):
    caplog.set_level("DEBUG")
    handle = client.post("/secrets", json={"value": SECRET}, headers=HEADERS).json()["handle"]
    response = client.post(
        "/runs",
        json={
            "ticket_id": "HOOK-102",
            "budget_preset": "200k",
            "secret_handle": handle,
            "claude_model": "opus",
        },
        headers=HEADERS,
    )
    assert response.status_code == 202
    assert service.started[-1] == ("HOOK-102", "200k", handle, "opus")
    assert SECRET not in response.text
    assert SECRET not in caplog.text


def test_post_secrets_accepts_uses_and_ttl(client):
    created = client.post(
        "/secrets", json={"value": SECRET, "uses": 3, "ttl_s": 900}, headers=HEADERS
    )
    assert created.status_code == 201
    assert created.json()["expires_in_s"] == 900
    handle = created.json()["handle"]
    codes = [
        client.post(f"/secrets/{handle}/redeem", headers=HEADERS).status_code for _ in range(4)
    ]
    assert codes == [200, 200, 200, 404]


@pytest.mark.parametrize(
    "extra",
    [{"uses": 21}, {"uses": 0}, {"ttl_s": 3601}, {"ttl_s": 0}, {"uses": "3"}, {"uses": True}],
)
def test_post_secrets_rejects_out_of_range_uses_or_ttl(client, extra):
    response = client.post("/secrets", json={"value": SECRET, **extra}, headers=HEADERS)
    assert response.status_code == 400
    assert response.json() == {"error": "invalid request body"}
    assert SECRET not in response.text


def test_delete_secret_revokes_it_and_is_idempotent(client):
    handle = client.post("/secrets", json={"value": SECRET, "uses": 3}, headers=HEADERS).json()[
        "handle"
    ]
    assert client.delete(f"/secrets/{handle}").status_code == 403
    assert client.delete(f"/secrets/{handle}", headers=HEADERS).status_code == 204
    assert client.post(f"/secrets/{handle}/redeem", headers=HEADERS).status_code == 404
    assert client.delete(f"/secrets/{handle}", headers=HEADERS).status_code == 204


REDEEM_KEY = "redeem-only-key"
REDEEM_HEADERS = {"X-Integration-Key": REDEEM_KEY}


def test_the_redeem_key_opens_redeem_and_status_of_a_handle_and_nothing_else(client):
    client.app.state.redeem_key = REDEEM_KEY
    handle = client.post("/secrets", json={"value": SECRET}, headers=HEADERS).json()["handle"]

    assert client.get(f"/secrets/{handle}", headers=REDEEM_HEADERS).status_code == 200
    redeemed = client.post(f"/secrets/{handle}/redeem", headers=REDEEM_HEADERS)
    assert redeemed.json() == {"value": SECRET}

    for method, path in [
        ("post", "/secrets"),
        ("post", "/runs"),
        ("get", "/runs"),
        ("get", "/runs/active"),
        ("get", "/rate"),
        ("get", "/config"),
        ("delete", f"/secrets/{handle}"),
    ]:
        assert getattr(client, method)(path, headers=REDEEM_HEADERS).status_code == 403, path


def test_the_integration_key_still_redeems_and_no_redeem_key_set_means_nothing_extra_opens(client):
    handle = client.post("/secrets", json={"value": SECRET}, headers=HEADERS).json()["handle"]
    assert client.get(f"/secrets/{handle}", headers=REDEEM_HEADERS).status_code == 403
    assert client.post(f"/secrets/{handle}/redeem", headers=HEADERS).json() == {"value": SECRET}


def test_an_empty_header_never_matches_an_empty_redeem_key(client):
    handle = client.post("/secrets", json={"value": SECRET}, headers=HEADERS).json()["handle"]
    assert client.get(f"/secrets/{handle}", headers={"X-Integration-Key": ""}).status_code == 403


def test_start_passes_the_owner_label_on_and_leaves_it_out_when_not_sent(client, service):
    base = {"ticket_id": "HOOK-102", "budget_preset": "200k"}
    assert client.post("/runs", json={**base, "owner": "ando"}, headers=HEADERS).status_code == 202
    assert service.owner == "ando"
    assert client.post("/runs", json=base, headers=HEADERS).status_code == 202
    assert service.owner is None


def test_artifacts_are_listed_and_read_for_a_run(client, service):
    service.views[RUN] = RunView(RUN, RunState.RUNNING, new_budget("200k"))

    listed = client.get(f"/runs/{RUN}/artifacts", headers=HEADERS)
    one = client.get(f"/runs/{RUN}/artifacts/spec.md?version=2", headers=HEADERS)

    assert listed.json()["artifacts"][0]["name"] == "spec.md"
    assert one.json()["version"] == 2 and one.json()["content"] == "# Spec"


def test_artifacts_of_an_unknown_run_or_name_are_404(client, service):
    service.views[RUN] = RunView(RUN, RunState.RUNNING, new_budget("200k"))

    assert client.get("/runs/run-NOPE-1-aaaaaaaa/artifacts", headers=HEADERS).status_code == 404
    assert client.get(f"/runs/{RUN}/artifacts/other.md", headers=HEADERS).status_code == 404


def test_artifacts_with_the_runner_down_are_503_and_need_the_key(client, service):
    assert client.get(f"/runs/{RUN}/artifacts").status_code == 403
    service.unavailable = True

    assert client.get(f"/runs/{RUN}/artifacts", headers=HEADERS).status_code == 503


def test_client_limiter_slides_per_client():
    from ticket_agent.api import ClientLimiter

    now = [0.0]
    lim = ClientLimiter(2, clock=lambda: now[0])
    assert lim.allow("a") and lim.allow("a")
    assert not lim.allow("a")
    assert lim.allow("b")
    now[0] = 61
    assert lim.allow("a")


def test_post_secrets_is_rate_limited_per_client(client):
    client.app.state.limiter._per_min = 2
    h = {**HEADERS, "X-Client-Id": "1.2.3.4"}
    codes = [client.post("/secrets", json={"value": "v"}, headers=h).status_code for _ in range(3)]
    assert codes == [201, 201, 429]
    other = {**HEADERS, "X-Client-Id": "5.6.7.8"}
    assert client.post("/secrets", json={"value": "v"}, headers=other).status_code == 201


# Metrics story 2 (#190): the wrapper's metrics routes, answered from the metrics database or a run's live view. The
# record is a real run.json of a seeded mock-stack run, as in test_metrics.py.
SEEDED_RUN = "run-6-e5a58b29"
SEEDED_RECORD = (Path(__file__).parent / "runs" / f"{SEEDED_RUN}.json").read_text()


@pytest.fixture
def metrics(client) -> FakeRunner:
    runner = FakeRunner()
    client.app.state.metrics = MetricsStore()
    client.app.state.runner = runner
    client.app.state.gateway = FakeGateway()
    return runner


async def test_the_worker_indexes_a_run_and_its_metrics_then_answer_from_the_index(client, metrics):
    await metrics.put_artifact(SEEDED_RUN, "run.json", SEEDED_RECORD, "end", "k")

    indexed = client.post(f"/metrics/runs/{SEEDED_RUN}", headers=HEADERS)
    run = client.get(f"/runs/{SEEDED_RUN}/metrics", headers=HEADERS)

    assert indexed.status_code == 200 and indexed.json()["steps"] == 7
    assert run.status_code == 200
    assert (run.json()["outcome"], run.json()["source"]) == ("COMPLETED", "run_json")
    assert client.post("/metrics/runs/run-9-aaaaaaaa", headers=HEADERS).status_code == 404


def test_a_run_in_flight_answers_from_its_live_view(client, service, metrics):
    view = RunView(RUN, RunState.AWAITING_PLAN_APPROVAL, new_budget("200k"))
    view.steps = [
        StepRow(Step.fetch_ticket, status=StepStatus.done, attempts=1, duration_ms=208),
        StepRow(Step.plan, status=StepStatus.done, attempts=1, duration_ms=491, tokens=443),
        StepRow(Step.approve_plan, status=StepStatus.waiting),
    ]
    view.budget.spent_tokens = 443
    service.views[RUN] = view

    body = client.get(f"/runs/{RUN}/metrics", headers=HEADERS).json()

    assert (body["outcome"], body["source"]) == ("AWAITING_PLAN_APPROVAL", "step_rows")
    assert [(s["step"], s["status"], s["job_id"]) for s in body["steps"]] == [
        ("fetch_ticket", "done", None),
        ("plan", "done", f"{RUN}-plan-1"),
        ("approve_plan", "waiting", None),
    ]
    assert body["tokens"]["value"] == 443
    assert client.get("/runs/run-NOPE-1-aaaaaaaa/metrics", headers=HEADERS).status_code == 404


def test_a_metrics_group_outside_the_set_or_window_is_a_422_listing_the_allowed_values(
    client, metrics
):
    group = client.get("/metrics/everything", headers=HEADERS)
    window = client.get("/metrics/summary?window=2d", headers=HEADERS)

    assert group.status_code == 422
    assert group.json() == {
        "error": "invalid_group",
        "allowed": [
            "summary",
            "flow",
            "cost",
            "workspace",
            "resources",
            "projects",
            "loops",
            "tools",
            "report",
            "snapshot",
        ],
    }
    assert window.status_code == 422
    assert window.json()["error"] == "invalid_window"
    assert client.get("/metrics/flow", headers={}).status_code == 403


async def test_the_summary_names_its_window_and_leaves_runs_in_flight_a_gap_when_unlisted(
    client, service, metrics, monkeypatch
):
    recorded = datetime.fromisoformat(json.loads(SEEDED_RECORD)["recorded_at"]).timestamp()
    client.app.state.metrics = MetricsStore(clock=lambda: recorded + 60)
    await metrics.put_artifact(SEEDED_RUN, "run.json", SEEDED_RECORD, "end", "k")
    client.post(f"/metrics/runs/{SEEDED_RUN}", headers=HEADERS)

    async def temporal_down():
        raise WorkerUnavailable()

    monkeypatch.setattr(service, "list", temporal_down)
    summary = client.get("/metrics/summary?window=1h", headers=HEADERS).json()

    assert summary["window"] == "1h"
    assert summary["cost"]["tokens"] == {
        "value": 409,
        "unit": "tokens",
        "better": "down",
        "source": "run_json",
        "partial": False,
        "window": "1h",
    }
    in_flight = summary["flow"]["runs_in_flight"]
    assert in_flight["value"] is None and in_flight["partial"] is True


async def test_the_loop_and_tool_endpoints_answer_for_a_project_and_refuse_an_unknown_one(
    client, metrics
):
    await metrics.put_artifact(SEEDED_RUN, "run.json", SEEDED_RECORD, "end", "k")
    recorded = datetime.fromisoformat(json.loads(SEEDED_RECORD)["recorded_at"]).timestamp()
    client.app.state.metrics = MetricsStore(clock=lambda: recorded + 60)
    client.post(f"/metrics/runs/{SEEDED_RUN}", headers=HEADERS)

    loops = client.get("/metrics/loops?project=fixture&by=build&window=90d", headers=HEADERS)
    tools = client.get("/metrics/tools?project=fixture&window=90d", headers=HEADERS)
    projects = client.get("/metrics/projects?window=90d", headers=HEADERS)
    unknown = client.get("/metrics/loops?project=nope", headers=HEADERS)
    bad_by = client.get("/metrics/tools?by=kind", headers=HEADERS)

    assert loops.status_code == 200 and loops.json()["groups"][0]["too_few"] is True
    assert tools.status_code == 200 and tools.json()["refusals"]
    assert [p["project"] for p in projects.json()["projects"]] == ["fixture"]
    assert unknown.status_code == 404
    assert unknown.json() == {"error": "unknown_project", "known": ["fixture"]}
    assert bad_by.status_code == 422 and bad_by.json()["allowed"] == ["tool", "build"]

    by_path = client.get("/metrics/projects/fixture/report?window=90d", headers=HEADERS)
    by_group = client.get("/metrics/report?project=fixture&window=90d", headers=HEADERS)
    no_project = client.get("/metrics/report", headers=HEADERS)
    assert by_path.status_code == 200 and "# Loops and tools: fixture" in by_path.json()["markdown"]
    assert by_group.json() == by_path.json()
    assert no_project.status_code == 422
    assert client.get("/metrics/projects/nope/report", headers=HEADERS).status_code == 404


def test_the_sampler_posts_a_report_and_the_resources_route_answers_it(client, metrics):
    at = time.time()
    body = {
        "at": at,
        "host": {"method": "proc", "cpu_pct": 25.0, "mem_bytes": 2**30, "mem_total_bytes": 2**33},
        "scopes": [
            {
                "scope": "sfct-run-6-e5a58b29-plan-1-9f3e.scope",
                "run_id": "run-6-e5a58b29",
                "method": "scope",
                "cpu_pct": 5.0,
                "mem_bytes": 2**28,
            }
        ],
    }

    sent = client.post("/metrics/samples", json=body, headers=HEADERS)
    answer = client.get("/metrics/resources?window=1h&by=run", headers=HEADERS)

    assert sent.status_code == 200
    assert answer.json()["runs"][0]["run_id"] == "run-6-e5a58b29"
    assert answer.json()["factory"]["cpu_share"]["value"] == 0.2
    assert client.post("/metrics/samples", json=body, headers={}).status_code == 403
    assert client.get("/metrics/resources?by=pod", headers=HEADERS).status_code == 422


def test_a_runs_metrics_carry_the_sampled_peak_and_it_is_null_for_a_run_with_no_samples(
    client, service, metrics
):
    """#293: the run metrics peak is the `by=run` peak of the same run, for a run in flight."""
    view = RunView(RUN, RunState.AWAITING_PLAN_APPROVAL, new_budget("200k"))
    service.views[RUN] = view
    before = client.get(f"/runs/{RUN}/metrics", headers=HEADERS).json()
    body = {
        "at": time.time(),
        "host": {"method": "proc", "cpu_pct": 25.0, "mem_bytes": 2**30, "mem_total_bytes": 2**33},
        "scopes": [
            {
                "scope": f"sfct-{RUN}-plan-1-9f3e.scope",
                "run_id": RUN,
                "method": "scope",
                "cpu_pct": 5.0,
                "mem_bytes": 2**28,
            }
        ],
    }
    client.post("/metrics/samples", json=body, headers=HEADERS)

    after = client.get(f"/runs/{RUN}/metrics", headers=HEADERS).json()
    by_run = client.get("/metrics/resources?window=1h&by=run", headers=HEADERS).json()["runs"][0]

    assert before["resource_peak"] is None and before["sampler"] == "offline"
    assert after["sampler"] == "online"
    assert (
        after["resource_peak"]["cpu_pct"]["value"],
        after["resource_peak"]["mem_bytes"]["value"],
    ) == (
        by_run["peak"]["cpu_pct"],
        by_run["peak"]["mem_bytes"],
    )
    assert after["resource_peak"]["methods"] == ["scope"]


def test_the_latest_snapshot_answers_by_both_paths_and_is_a_404_before_one_exists(
    client, metrics, tmp_path
):
    """Metrics story 9 (#197): `/metrics/snapshots/latest`, and `/metrics/snapshot` for the `group=snapshot` webhook."""
    client.app.state.snapshots = tmp_path
    assert client.get("/metrics/snapshots/latest", headers=HEADERS).status_code == 404
    (tmp_path / "metrics-snapshot-2026-12.json").write_text('{"month": "2026-12"}')
    (tmp_path / "metrics-snapshot-2026-12.md").write_text("# Metrics for 2026-12\n")

    for path in ("/metrics/snapshots/latest", "/metrics/snapshot"):
        answer = client.get(path, headers=HEADERS)
        assert answer.status_code == 200
        assert answer.json()["month"] == "2026-12"
        assert answer.json()["report"].startswith("# Metrics for")


def test_start_on_a_ticket_the_tracker_refuses_is_a_403_with_its_reason(client):
    response = client.post(
        "/runs", json={"ticket_id": "stranger", "budget_preset": "200k"}, headers=HEADERS
    )

    assert response.status_code == 403
    assert response.json() == {
        "error": "ticket_refused",
        "message": "Opened by a-stranger, who is not the repository owner.",
    }

# Ticket-to-MR agent: slice 1 (skeleton end to end) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A user opens the web app, picks a seeded ticket and a budget preset, presses Start, and watches a run go from start to `COMPLETED` through every layer (web, n8n, wrapper, Temporal, worker, n8n integration, mock JIRA), with stub steps after the ticket fetch.

**Architecture:** Four reusable systems with narrow interfaces: `n8n_integration` (a domain-neutral client plus Temporal error adapter for calling n8n integration webhooks), `mock_apis` (stateful fake JIRA, later GitLab and LLM), `ticket_agent` (the run workflow, activities, wrapper service and API), and the n8n workflow set deployed by one script. The web app has a typed API client, a theme, shared components and two feature pages. Activities already carry their final names and shapes, so later slices only change what is inside them.

**Tech Stack:** Python 3.12, temporalio 1.34, FastAPI, httpx, pytest; n8n 2.4.4; React, TypeScript, Vite, Tailwind v4, TanStack Query, Vitest.

**Spec:** `docs/superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md` (status approved). Design references: `docs/design/ui-theme.md`, `docs/design/ui-user-story.md`.

## Global Constraints

- Python `>=3.12`. `temporalio>=1.34.0`. Pydantic only at the HTTP edge. Temporal I/O uses dataclasses.
- Task queue `ticket-to-mr`. Run id and workflow id `run-<ticket_key>-<8 hex>`. `TicketToMrWorkflow.run(RunInput{ticket_key, preset})`. Query `get_view` returns `RunView`.
- Presets: `25k` is Plan 5k and Implement 20k. `50k` is 10k and 40k. `100k` is 20k and 80k. The total is the sum.
- Web to n8n paths: `GET /webhook/tickets`, `POST /webhook/runs`, `GET /webhook/runs`, `GET /webhook/run?id=<run_id>`. Route parameters are not used.
- Wrapper paths: `GET /healthz` (no key), `POST /runs`, `GET /runs`, `GET /runs/{id}`. Every wrapper call from n8n carries `X-Integration-Key`.
- Activity to n8n integration webhooks: `POST {N8N_BASE_URL}/webhook/int/<name>` with `X-Integration-Key`. Names in slice 1: `jira-get-issue`, `jira-search`.
- Integration error contract: on failure the workflow answers the upstream HTTP status with `{error: {status, retryable, retry_after_s?, message}}`. 429, 408 and 5xx are retryable. Other 4xx are not.
- Retry policies: LLM activities start at 2s, x2, max interval 30s, 5 attempts, 60s start-to-close. Other activities start at 3s, x2, max interval 20s, 5 attempts, 20s start-to-close.
- n8n: webhooks use production URLs and a Respond to Webhook node. The integration key is one Header Auth credential named `Integration Key`. n8n answers 403 without running the workflow when the header is missing or wrong. The wrapper also answers 403.
- n8n workflow JSON files live in `workflows/` and are named `api-*`, `int-*` or `lib-*`. The workflow `name` equals the file name without `.json`.
- Env names: `TEMPORAL_ADDRESS`, `N8N_BASE_URL`, `INTEGRATION_KEY`, `STUB_DELAY_S`, `TASK_QUEUE`, `MOCK_DB_PATH`, and in n8n `MOCK_JIRA_URL`, `MOCK_ADMIN_URL`, `WRAPPER_URL`.
- Docker network `ai-atm`. Service names `n8n`, `temporal`, `wrapper`, `worker`, `mock-apis`.
- Web: Vite dev server on port 5173 proxying `/webhook` to `http://localhost`. Theme B tokens from `docs/design/ui-theme.md`. Polling every 2s while a run is not terminal.
- Never use the em dash character. Commit messages follow `<type>(<context>): [no-issue] <message>`. Do not add a co-author line.
- Run Python tests with `cd python && uv run pytest`. In a git worktree, pass the main checkout's gitignored env files to `docker compose` with `--env-file`.

## Review Focus

Input classes and failure modes the spec implies but a happy-path task would not test. Each has an owning test.

- Invalid ticket keys and presets (`hook-102`, `HOOK-102; x`, `25K`, empty) must give a `400`, never start a run. Owner: Task 4 (`test_start_rejects_invalid_requests`, `test_start_validation_returns_400`).
- A run view requested while the worker is down must fail fast with `503 worker_unavailable`, not hang. Owner: Task 4 (`test_get_without_a_worker_raises_worker_unavailable`, `test_worker_down_returns_503`).
- Two runs on the same ticket must not collide. Owner: Task 4 (`test_two_runs_on_one_ticket_get_distinct_ids`).
- A wrong integration key, an unreachable n8n, or an unknown ticket must end the run as `FAILED` with a readable error, never hang. Owner: Task 1 (`test_plain_text_403_is_not_retryable`, `test_connect_error_is_retryable`) and Task 3 (`test_unknown_ticket_fails_fast`, `test_retryable_errors_stop_after_five_attempts`).
- A ticket with no acceptance criteria or a missing description (BUG-404) must flow through n8n and the UI without errors. Owner: Task 2 (`test_ticket_without_acceptance_criteria`), Task 7 (check script, ticket `BUG-404`) and Task 11 (`renders a completed run`).
- A failed start request in the browser (429, 503, network) must keep the user's selections and show a message. Owner: Task 10 (`keeps the selection and shows the error when starting fails`).

## File Structure

```
python/
  n8n_integration/            reusable: call n8n integration webhooks from any worker
    __init__.py
    errors.py                 IntegrationError, retryable classification
    client.py                 IntegrationClient, IntegrationCaller protocol
    temporal.py               IntegrationError to ApplicationError
    testing.py                FakeIntegrationClient for tests
  mock_apis/                  reusable: fake external services
    __init__.py
    seed.py                   16 seeded tickets
    db.py                     SQLite store with reset
    jira.py                   JIRA v3 router
    admin.py                  /_admin routes
    app.py                    create_app factory
  ticket_agent/               the PoC domain
    __init__.py
    models.py                 dataclass contract shapes
    budget.py                 presets, new_budget, cost
    config.py                 Settings from env
    activities.py             Activities class (one real, four stubs)
    workflows.py              TicketToMrWorkflow
    worker.py                 build_worker, main
    service.py                RunService (start, get, list) and its errors
    api.py                    FastAPI wrapper factory
  tests/{n8n_integration,mock_apis,ticket_agent}/
scripts/
  lib/n8n.sh                  shared config and REST helpers
  deploy-workflows.sh         upsert workflows/*.json into n8n
  check-ticket-agent.sh       end-to-end check through n8n
workflows/                    lib-integration-response, int-jira-get-issue, int-jira-search,
                              api-tickets, api-runs-start, api-runs-list, api-run-get
web/src/
  lib/{types,api,queries,theme,utils}.ts
  components/{StateBadge,StepTimeline,Meter,ThemeToggle}.tsx and components/ui/{button,card}.tsx
  features/{start/StartPage,run/RunPage}.tsx
  App.tsx, main.tsx, index.css, test/
```

---

### Task 1: `n8n_integration` library and Python test harness

**Files:**
- Modify: `python/pyproject.toml`
- Create: `python/n8n_integration/{__init__,errors,client,temporal,testing}.py`
- Create: `python/tests/n8n_integration/{test_client,test_temporal}.py`

**Interfaces:**
- Produces: `IntegrationError(status: int, message: str, retryable: bool, retry_after_s: float | None = None)`.
- Produces: `IntegrationClient(base_url: str, key: str, timeout_s: float = 30.0, transport=None)` with `async call(name: str, payload: dict) -> Any` and `async aclose()`.
- Produces: `IntegrationCaller` protocol (`async call(name, payload) -> Any`), `to_application_error(err: IntegrationError) -> ApplicationError`, `FakeIntegrationClient(results: dict | None, error: IntegrationError | None)` with `.calls`.

- [ ] **Step 1: Configure pytest**

Append to `python/pyproject.toml` (the file already has `[dependency-groups]` and `[tool.pytest.ini_options]` with `asyncio_mode`). Replace the `[tool.pytest.ini_options]` table with:

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
pythonpath = ["."]
testpaths = ["tests"]
addopts = "--import-mode=importlib"
```

- [ ] **Step 2: Write the failing tests**

`python/tests/n8n_integration/test_client.py`:

```python
import httpx
import pytest

from n8n_integration.client import IntegrationClient
from n8n_integration.errors import IntegrationError


def make_client(handler) -> IntegrationClient:
    return IntegrationClient("http://n8n", "secret", transport=httpx.MockTransport(handler))


async def test_success_returns_json_and_sends_key_and_path():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers["x-integration-key"]
        seen["body"] = request.content
        return httpx.Response(200, json={"key": "HOOK-102"})

    result = await make_client(handler).call("jira-get-issue", {"ticket_key": "HOOK-102"})

    assert result == {"key": "HOOK-102"}
    assert seen["url"] == "http://n8n/webhook/int/jira-get-issue"
    assert seen["key"] == "secret"
    assert b"HOOK-102" in seen["body"]


async def test_list_results_are_returned():
    client = make_client(lambda request: httpx.Response(200, json=[{"key": "A-1"}]))
    assert await client.call("jira-search", {}) == [{"key": "A-1"}]


async def test_contract_error_body_is_used():
    body = {"error": {"status": 500, "retryable": True, "message": "boom"}}
    client = make_client(lambda request: httpx.Response(500, json=body))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert (exc.value.status, exc.value.retryable, exc.value.message) == (500, True, "boom")


async def test_retry_after_is_carried():
    body = {"error": {"status": 429, "retryable": True, "retry_after_s": 12, "message": "slow down"}}
    client = make_client(lambda request: httpx.Response(429, json=body))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert exc.value.retry_after_s == 12


async def test_plain_text_403_is_not_retryable():
    client = make_client(lambda request: httpx.Response(403, text="Authorization data is wrong!"))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert exc.value.status == 403
    assert exc.value.retryable is False
    assert "Authorization" in exc.value.message


async def test_5xx_without_contract_body_is_retryable():
    client = make_client(lambda request: httpx.Response(502, text="bad gateway"))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert exc.value.retryable is True


async def test_timeout_is_retryable_504():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(IntegrationError) as exc:
        await make_client(handler).call("x", {})

    assert (exc.value.status, exc.value.retryable) == (504, True)


async def test_connect_error_is_retryable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(IntegrationError) as exc:
        await make_client(handler).call("x", {})

    assert (exc.value.status, exc.value.retryable) == (503, True)


async def test_non_json_success_is_a_non_retryable_502():
    client = make_client(lambda request: httpx.Response(200, text="<html>"))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert (exc.value.status, exc.value.retryable) == (502, False)


def test_empty_key_is_rejected():
    with pytest.raises(ValueError):
        IntegrationClient("http://n8n", "")
```

`python/tests/n8n_integration/test_temporal.py`:

```python
from datetime import timedelta

from n8n_integration.errors import IntegrationError
from n8n_integration.temporal import to_application_error


def test_retryable_error_keeps_retrying_and_carries_retry_after():
    err = to_application_error(IntegrationError(429, "slow down", True, 12))

    assert err.non_retryable is False
    assert err.next_retry_delay == timedelta(seconds=12)
    assert err.type == "IntegrationError"
    assert "slow down" in str(err)


def test_non_retryable_error_stops_retries():
    err = to_application_error(IntegrationError(404, "no such ticket", False))

    assert err.non_retryable is True
    assert err.next_retry_delay is None
```

- [ ] **Step 3: Run the tests and see them fail**

Run: `cd python && uv run pytest tests/n8n_integration -v`
Expected: collection errors, `ModuleNotFoundError: No module named 'n8n_integration'`.

- [ ] **Step 4: Implement the library**

`python/n8n_integration/errors.py`:

```python
class IntegrationError(Exception):
    """A failed call to an n8n integration webhook, already classified for retry."""

    def __init__(self, status: int, message: str, retryable: bool, retry_after_s: float | None = None) -> None:
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message
        self.retryable = retryable
        self.retry_after_s = retry_after_s


def is_retryable_status(status: int) -> bool:
    return status in (408, 429) or status >= 500
```

`python/n8n_integration/client.py`:

```python
from typing import Any, Protocol

import httpx

from n8n_integration.errors import IntegrationError, is_retryable_status


class IntegrationCaller(Protocol):
    async def call(self, name: str, payload: dict) -> Any: ...


class IntegrationClient:
    """Calls n8n integration webhooks (`/webhook/int/<name>`) and classifies failures."""

    def __init__(
        self,
        base_url: str,
        key: str,
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not key:
            raise ValueError("integration key must not be empty")
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"X-Integration-Key": key},
            timeout=timeout_s,
            transport=transport,
        )

    async def call(self, name: str, payload: dict) -> Any:
        try:
            response = await self._http.post(f"/webhook/int/{name}", json=payload)
        except httpx.TimeoutException as err:
            raise IntegrationError(504, f"timeout calling {name}", True) from err
        except httpx.TransportError as err:
            raise IntegrationError(503, f"cannot reach n8n: {err}", True) from err
        if response.is_success:
            try:
                return response.json()
            except ValueError as err:
                raise IntegrationError(502, f"{name} returned a non-JSON response", False) from err
        raise self._error_from(response)

    async def aclose(self) -> None:
        await self._http.aclose()

    @staticmethod
    def _error_from(response: httpx.Response) -> IntegrationError:
        try:
            err = response.json()["error"]
            return IntegrationError(
                int(err.get("status", response.status_code)),
                str(err.get("message", "")),
                bool(err["retryable"]),
                err.get("retry_after_s"),
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            return IntegrationError(
                response.status_code,
                response.text[:200] or response.reason_phrase,
                is_retryable_status(response.status_code),
            )
```

`python/n8n_integration/temporal.py`:

```python
from datetime import timedelta

from temporalio.exceptions import ApplicationError

from n8n_integration.errors import IntegrationError


def to_application_error(err: IntegrationError) -> ApplicationError:
    delay = timedelta(seconds=err.retry_after_s) if err.retry_after_s else None
    return ApplicationError(
        err.message,
        type="IntegrationError",
        non_retryable=not err.retryable,
        next_retry_delay=delay,
    )
```

`python/n8n_integration/testing.py`:

```python
from typing import Any

from n8n_integration.errors import IntegrationError


class FakeIntegrationClient:
    """Stands in for IntegrationClient in tests: canned results by webhook name, or one error."""

    def __init__(self, results: dict[str, Any] | None = None, error: IntegrationError | None = None) -> None:
        self.results = results or {}
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    async def call(self, name: str, payload: dict) -> Any:
        self.calls.append((name, payload))
        if self.error is not None:
            raise self.error
        return self.results[name]
```

`python/n8n_integration/__init__.py`:

```python
from n8n_integration.client import IntegrationCaller, IntegrationClient
from n8n_integration.errors import IntegrationError

__all__ = ["IntegrationCaller", "IntegrationClient", "IntegrationError"]
```

- [ ] **Step 5: Run the tests and see them pass**

Run: `cd python && uv run pytest tests/n8n_integration -v`
Expected: 11 passed.

- [ ] **Step 6: Commit**

```bash
git add python/pyproject.toml python/n8n_integration python/tests/n8n_integration
git commit -m "feat(python): [no-issue] add n8n_integration client library"
```

---

### Task 2: `mock_apis` service (JIRA slice)

**Files:**
- Create: `python/mock_apis/{__init__,seed,db,jira,admin,app}.py`
- Create: `python/tests/mock_apis/{test_seed,test_jira}.py`
- Modify: `stacks/ticket-agent/compose.yaml` (command uses the app factory)

**Interfaces:**
- Produces: `create_app(db_path: str | None = None) -> FastAPI`. Reads `MOCK_DB_PATH` (default `mock.db`) when no path is given.
- Produces: `Database(path)` with `init()`, `reset()`, `get_ticket(key) -> dict | None`, `list_tickets(projects: list[str] | None) -> list[dict]`, `count() -> int`. A ticket dict has `key, project, summary, type, priority, labels, description, acceptance, sim`.
- Produces: JIRA v3 routes under `/jira`: `GET /rest/api/3/issue/{key}`, `GET /rest/api/3/search?jql=&maxResults=`. Admin routes: `POST /_admin/reset`, `GET /_admin/config`. `GET /healthz`.
- Produces: `parse_projects(jql: str) -> list[str] | None`.

- [ ] **Step 1: Write the failing tests**

`python/tests/mock_apis/test_seed.py`:

```python
from mock_apis.seed import SEED_TICKETS


def test_sixteen_tickets_four_per_project():
    projects = [t["key"].split("-")[0] for t in SEED_TICKETS]

    assert len(SEED_TICKETS) == 16
    assert {p: projects.count(p) for p in set(projects)} == {"HOOK": 4, "BILL": 4, "AUTH": 4, "BUG": 4}


def test_keys_are_unique_and_profiles_are_known():
    keys = [t["key"] for t in SEED_TICKETS]

    assert len(set(keys)) == 16
    assert {t["sim"] for t in SEED_TICKETS} <= {"small", "medium", "large", "ambiguous"}


def test_the_vague_bug_is_ambiguous():
    bug = next(t for t in SEED_TICKETS if t["key"] == "BUG-404")

    assert bug["sim"] == "ambiguous"
    assert bug["acceptance"] == []
```

`python/tests/mock_apis/test_jira.py`:

```python
import pytest
from fastapi.testclient import TestClient

from mock_apis.app import create_app
from mock_apis.jira import parse_projects


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "mock.db")))


def adf_text(node) -> str:
    if node.get("type") == "text":
        return node["text"]
    return "".join(adf_text(child) for child in node.get("content", []))


def test_get_issue_has_the_jira_v3_shape(client):
    response = client.get("/jira/rest/api/3/issue/HOOK-102")

    body = response.json()
    assert response.status_code == 200
    assert body["key"] == "HOOK-102"
    assert body["fields"]["project"]["key"] == "HOOK"
    assert body["fields"]["issuetype"]["name"] in {"Story", "Task", "Bug"}
    assert body["fields"]["priority"]["name"] in {"High", "Medium", "Low"}
    assert body["fields"]["description"]["type"] == "doc"
    assert "HMAC" in adf_text(body["fields"]["description"])
    assert len(body["fields"]["customfield_10100"]) >= 1


def test_unknown_issue_is_a_jira_style_404(client):
    response = client.get("/jira/rest/api/3/issue/NOPE-1")

    assert response.status_code == 404
    assert response.json()["errorMessages"] == ["Issue does not exist or you do not have permission to see it."]


def test_ticket_without_acceptance_criteria(client):
    body = client.get("/jira/rest/api/3/issue/BUG-404").json()

    assert body["fields"]["customfield_10100"] == []


def test_search_returns_everything_without_a_project_clause(client):
    body = client.get("/jira/rest/api/3/search").json()

    assert body["total"] == 16
    assert len(body["issues"]) == 16


def test_search_filters_by_project(client):
    body = client.get("/jira/rest/api/3/search", params={"jql": "project in (HOOK, BILL)"}).json()

    assert {i["fields"]["project"]["key"] for i in body["issues"]} == {"HOOK", "BILL"}
    assert body["total"] == 8


@pytest.mark.parametrize(
    ("jql", "expected"),
    [
        ("", None),
        ("project = HOOK", ["HOOK"]),
        ("project in (HOOK,BILL)", ["HOOK", "BILL"]),
        ("project in (HOOK, BILL) ORDER BY key", ["HOOK", "BILL"]),
        ("project = bug and type = Bug", ["BUG"]),
        ("status = Open", None),
    ],
)
def test_parse_projects(jql, expected):
    assert parse_projects(jql) == expected


def test_reset_restores_the_seed(client):
    client.app.state.db.delete_for_test("HOOK-101")
    assert client.get("/jira/rest/api/3/issue/HOOK-101").status_code == 404

    assert client.post("/_admin/reset").json() == {"status": "reset", "tickets": 16}
    assert client.get("/jira/rest/api/3/issue/HOOK-101").status_code == 200


def test_health(client):
    assert client.get("/healthz").json() == {"status": "ok"}
```

- [ ] **Step 2: Run the tests and see them fail**

Run: `cd python && uv run pytest tests/mock_apis -v`
Expected: collection errors, `ModuleNotFoundError: No module named 'mock_apis'`.

- [ ] **Step 3: Implement the seed data**

`python/mock_apis/seed.py`:

```python
def _t(key, type_, priority, sim, summary, description, acceptance, labels):
    return {
        "key": key,
        "project": key.split("-")[0],
        "type": type_,
        "priority": priority,
        "sim": sim,
        "summary": summary,
        "description": description,
        "acceptance": acceptance,
        "labels": labels,
    }


SEED_TICKETS = [
    _t("HOOK-101", "Story", "Medium", "medium", "Add exponential backoff to outbound webhook delivery",
       "Failed deliveries are retried three times straight away and then dropped. Retry with exponential backoff and jitter so a slow receiver is not hammered.",
       ["First retry after 1 second, doubling up to 5 minutes", "Add 20 percent jitter to each delay", "Stop after 8 attempts and mark the delivery failed"],
       ["webhooks", "reliability"]),
    _t("HOOK-102", "Story", "Medium", "small", "Sign webhook payloads with HMAC-SHA256",
       "Receivers cannot verify that a payload came from us. Add an X-Signature header computed from the raw body and a per-endpoint secret.",
       ["Header is the hex HMAC-SHA256 of the raw body", "The secret is stored per endpoint", "The webhook guide documents verification"],
       ["webhooks", "security"]),
    _t("HOOK-103", "Task", "High", "large", "Add a dead-letter queue for failed deliveries",
       "Deliveries that use up their retries simply disappear. Keep them in a dead-letter queue so support can inspect and replay them.",
       ["Failed deliveries are stored with payload and last error", "A replay endpoint puts a delivery back on the queue", "Entries expire after 30 days"],
       ["webhooks", "support"]),
    _t("HOOK-104", "Task", "Low", "medium", "Expose a paginated delivery log endpoint",
       "Customers ask what we sent them. Expose the last 30 days of delivery attempts through a paginated API.",
       ["GET /deliveries supports cursor pagination", "Each entry shows status code and latency", "Filter by endpoint and by status"],
       ["webhooks", "api"]),
    _t("BILL-201", "Story", "High", "large", "Prorate the invoice on a mid-cycle plan change",
       "Upgrading mid-cycle charges the full new price for the whole period. Prorate the difference by the days that remain.",
       ["Credit the unused days of the old plan", "Charge the remaining days of the new plan", "Show both lines on the invoice"],
       ["billing", "invoices"]),
    _t("BILL-202", "Story", "Low", "medium", "Let customers download invoices as PDF",
       "Invoices can only be viewed on screen. Add a PDF download that matches the on-screen layout.",
       ["A download button on the invoice page", "The PDF includes the tax breakdown", "The file name is the invoice number"],
       ["billing", "invoices"]),
    _t("BILL-203", "Task", "Low", "small", "Add a currency field to the invoice model",
       "Invoices assume USD. Add a currency column with a migration so other currencies can follow.",
       ["The migration adds currency with default USD", "Existing invoices are backfilled", "The model and serializer expose the field"],
       ["billing", "database"]),
    _t("BILL-204", "Task", "Medium", "medium", "Email a receipt after a successful payment",
       "Customers get no confirmation after paying. Send a receipt email when a payment succeeds.",
       ["The email is sent within one minute of the payment", "It includes the invoice number and amount", "It is not sent for failed payments"],
       ["billing", "email"]),
    _t("AUTH-301", "Story", "High", "large", "Add time-based one-time password (TOTP) login",
       "Add optional two-factor login with an authenticator app.",
       ["Enrol by scanning a QR code", "Login asks for a 6-digit code once enrolled", "Ten single-use recovery codes are issued"],
       ["auth", "security"]),
    _t("AUTH-302", "Story", "Medium", "medium", "Reset passwords with an email link that expires after 1 hour",
       "Users who forget their password have to contact support. Add a self-service reset by email.",
       ["The link expires after 1 hour", "The link works only once", "The response is the same whether or not the email exists"],
       ["auth", "email"]),
    _t("AUTH-303", "Task", "Medium", "small", "Rate-limit login attempts per IP address",
       "Login can be tried without limit. Throttle repeated failures from one address.",
       ["Block after 10 failures in 5 minutes", "Answer 429 with a Retry-After header", "A successful login resets the counter"],
       ["auth", "security"]),
    _t("AUTH-304", "Task", "Low", "medium", "List and revoke active sessions",
       "Users cannot see where they are logged in. Add a session list with a revoke action.",
       ["The list shows device and last seen time", "Revoking ends that session at once", "The current session is marked"],
       ["auth", "api"]),
    _t("BUG-401", "Bug", "Medium", "small", "Invoice total is off by one cent after rounding",
       "Totals are rounded per line, so some invoices differ from the sum of their lines by one cent.",
       ["Round once, on the invoice total", "Add a regression test with a three-line invoice"],
       ["billing", "bug"]),
    _t("BUG-402", "Bug", "Medium", "medium", "Webhook retries still fire after an endpoint is disabled",
       "Disabling an endpoint stops new events but queued retries keep being sent to it.",
       ["Queued retries for a disabled endpoint are cancelled", "Re-enabling the endpoint does not resend them"],
       ["webhooks", "bug"]),
    _t("BUG-403", "Bug", "High", "small", "Login page returns 500 when the email contains a plus sign",
       "Emails like name+tag@example.com make the login page fail with a server error.",
       ["Emails containing + log in normally", "Add a regression test for the login form"],
       ["auth", "bug"]),
    _t("BUG-404", "Bug", "Low", "ambiguous", "Fix the flaky thing in checkout",
       "Checkout sometimes fails. Make it stable.",
       [],
       ["checkout", "bug"]),
]
```

- [ ] **Step 4: Implement the store, routes and app**

`python/mock_apis/db.py`:

```python
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from mock_apis.seed import SEED_TICKETS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    key TEXT PRIMARY KEY, project TEXT NOT NULL, summary TEXT NOT NULL, type TEXT NOT NULL,
    priority TEXT NOT NULL, labels TEXT NOT NULL, description TEXT NOT NULL,
    acceptance TEXT NOT NULL, sim TEXT NOT NULL
)
"""


class Database:
    """SQLite store for the mock services. One short-lived connection per call keeps it thread safe."""

    def __init__(self, path: str) -> None:
        self._path = path

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self._conn() as conn:
            conn.execute(_SCHEMA)
            if conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
                conn.executemany(
                    "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (t["key"], t["project"], t["summary"], t["type"], t["priority"],
                         json.dumps(t["labels"]), t["description"], json.dumps(t["acceptance"]), t["sim"])
                        for t in SEED_TICKETS
                    ],
                )

    def reset(self) -> None:
        with self._conn() as conn:
            conn.execute("DROP TABLE IF EXISTS tickets")
        self.init()

    def count(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]

    def get_ticket(self, key: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
        return self._to_dict(row) if row else None

    def list_tickets(self, projects: list[str] | None) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM tickets ORDER BY key").fetchall()
        tickets = [self._to_dict(row) for row in rows]
        if projects is None:
            return tickets
        return [t for t in tickets if t["project"] in projects]

    def delete_for_test(self, key: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM tickets WHERE key = ?", (key,))

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict:
        ticket = dict(row)
        ticket["labels"] = json.loads(ticket["labels"])
        ticket["acceptance"] = json.loads(ticket["acceptance"])
        return ticket
```

`python/mock_apis/jira.py`:

```python
import re

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/jira")

_PROJECT_CLAUSE = re.compile(r"project\s*(?:=|in)\s*\(?([^)]*?)\)?\s*(?:and\b|order\b|$)", re.IGNORECASE)


def parse_projects(jql: str) -> list[str] | None:
    """Project keys named by a `project = X` or `project in (X, Y)` clause, or None for no filter."""
    match = _PROJECT_CLAUSE.search(jql)
    if not match:
        return None
    return [token.upper() for token in re.findall(r"[A-Za-z][A-Za-z0-9_]*", match.group(1))]


def _adf(text: str) -> dict:
    return {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}


def to_issue(ticket: dict) -> dict:
    number = int(ticket["key"].split("-")[1])
    return {
        "id": str(10000 + number),
        "key": ticket["key"],
        "self": f"http://mock-apis:8000/jira/rest/api/3/issue/{ticket['key']}",
        "fields": {
            "summary": ticket["summary"],
            "description": _adf(ticket["description"]),
            "issuetype": {"name": ticket["type"]},
            "priority": {"name": ticket["priority"]},
            "labels": ticket["labels"],
            "project": {"key": ticket["project"]},
            "status": {"name": "To Do"},
            "customfield_10100": ticket["acceptance"],
        },
    }


@router.get("/rest/api/3/issue/{key}")
def get_issue(key: str, request: Request):
    ticket = request.app.state.db.get_ticket(key)
    if ticket is None:
        return JSONResponse(
            status_code=404,
            content={"errorMessages": ["Issue does not exist or you do not have permission to see it."], "errors": {}},
        )
    return to_issue(ticket)


@router.get("/rest/api/3/search")
def search(request: Request, jql: str = "", maxResults: int = 50):
    tickets = request.app.state.db.list_tickets(parse_projects(jql))[:maxResults]
    return {"startAt": 0, "maxResults": maxResults, "total": len(tickets), "issues": [to_issue(t) for t in tickets]}
```

`python/mock_apis/admin.py`:

```python
from fastapi import APIRouter, Request

router = APIRouter(prefix="/_admin")


@router.post("/reset")
def reset(request: Request):
    db = request.app.state.db
    db.reset()
    return {"status": "reset", "tickets": db.count()}


@router.get("/config")
def config(request: Request):
    return {"tickets": request.app.state.db.count()}
```

`python/mock_apis/app.py`:

```python
import os

from fastapi import FastAPI

from mock_apis import admin, jira
from mock_apis.db import Database


def create_app(db_path: str | None = None) -> FastAPI:
    app = FastAPI(title="mock-apis")
    db = Database(db_path or os.environ.get("MOCK_DB_PATH", "mock.db"))
    db.init()
    app.state.db = db
    app.include_router(jira.router)
    app.include_router(admin.router)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app
```

`python/mock_apis/__init__.py`: empty file.

- [ ] **Step 5: Run the tests and see them pass**

Run: `cd python && uv run pytest tests/mock_apis -v`
Expected: 17 passed.

- [ ] **Step 6: Point the compose command at the factory**

In `stacks/ticket-agent/compose.yaml` change the `mock-apis` command:

```yaml
    command: uvicorn mock_apis.app:create_app --factory --host 0.0.0.0 --port 8000
```

- [ ] **Step 7: Commit**

```bash
git add python/mock_apis python/tests/mock_apis stacks/ticket-agent/compose.yaml
git commit -m "feat(python): [no-issue] add mock JIRA service with 16 seeded tickets"
```

---

### Task 3: `ticket_agent` models, activities, workflow and worker

**Files:**
- Create: `python/ticket_agent/{__init__,models,budget,config,activities,workflows,worker}.py`
- Create: `python/tests/ticket_agent/{conftest,test_budget,test_workflow}.py`

**Interfaces:**
- Consumes: `IntegrationCaller`, `IntegrationError`, `to_application_error`, `FakeIntegrationClient` from Task 1.
- Produces (models.py): `RunState`, `Step`, `StepStatus` (all `StrEnum`), and dataclasses `RunInput(ticket_key, preset)`, `TicketRef`, `StepRow`, `PhaseBudget`, `Budget`, `RunView`, `RunSummary`.
- Produces (budget.py): `PRESETS: dict[str, tuple[int, int]]`, `new_budget(preset) -> Budget`, `cost_usd(input_tokens, output_tokens) -> float`.
- Produces (config.py): `Settings.from_env()` with `temporal_address, task_queue, n8n_base_url, integration_key, stub_delay_s`.
- Produces (activities.py): `Activities(n8n: IntegrationCaller, stub_delay_s: float)` with `fetch_ticket(ticket_key) -> dict`, `llm_plan(ticket, feedback, max_tokens) -> dict`, `llm_implement(ticket, plan_md, feedback, max_tokens) -> dict`, `open_mr(run_id, ticket_key, title, description, diff) -> dict`, `comment_ticket(ticket_key, body) -> dict`.
- Produces (workflows.py): `TicketToMrWorkflow` with `run(RunInput) -> RunView` and query `get_view() -> RunView`.
- Produces (worker.py): `build_worker(client, n8n, task_queue, stub_delay_s) -> Worker` and `main()`.

- [ ] **Step 1: Write the failing tests**

`python/tests/ticket_agent/conftest.py`:

```python
import asyncio

import pytest
from temporalio.testing import WorkflowEnvironment


@pytest.fixture
async def skip_env():
    async with await WorkflowEnvironment.start_time_skipping() as env:
        yield env


@pytest.fixture
async def local_env():
    async with await WorkflowEnvironment.start_local() as env:
        yield env


@pytest.fixture
def ticket() -> dict:
    return {
        "key": "HOOK-102",
        "summary": "Sign webhook payloads with HMAC-SHA256",
        "description": "Receivers cannot verify a payload.",
        "type": "Story",
        "priority": "Medium",
        "labels": ["webhooks"],
        "acceptance_criteria": ["Header is the hex HMAC of the raw body"],
    }


@pytest.fixture
def eventually():
    async def wait(check, timeout_s: float = 10.0):
        deadline = asyncio.get_running_loop().time() + timeout_s
        while True:
            value = await check()
            if value:
                return value
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError("condition not met in time")
            await asyncio.sleep(0.2)

    return wait
```

`python/tests/ticket_agent/test_budget.py`:

```python
import pytest

from ticket_agent.budget import PRESETS, cost_usd, new_budget


@pytest.mark.parametrize(
    ("preset", "plan", "implement", "total"),
    [("25k", 5_000, 20_000, 25_000), ("50k", 10_000, 40_000, 50_000), ("100k", 20_000, 80_000, 100_000)],
)
def test_presets_split_plan_and_implement(preset, plan, implement, total):
    budget = new_budget(preset)

    assert budget.total_tokens == total
    assert budget.phases["plan"].allowance == plan
    assert budget.phases["implement"].allowance == implement
    assert budget.spent_tokens == 0


def test_unknown_preset_is_a_key_error():
    with pytest.raises(KeyError):
        new_budget("25K")


def test_all_presets_are_listed():
    assert set(PRESETS) == {"25k", "50k", "100k"}


def test_cost_uses_per_token_rates():
    assert cost_usd(1_000_000, 0) == 3.0
    assert cost_usd(0, 1_000_000) == 15.0
```

`python/tests/ticket_agent/test_workflow.py`:

```python
from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient
from ticket_agent.models import RunInput, RunState, Step, StepStatus
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

TASK_QUEUE = "test-queue"
RUN_ID = "run-HOOK-102-aaaaaaaa"


def start(env, preset: str = "50k"):
    return env.client.execute_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", preset), id=RUN_ID, task_queue=TASK_QUEUE
    )


async def test_happy_path_completes_every_step(skip_env, ticket):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.state == RunState.COMPLETED
    assert [s.step for s in view.steps] == [Step.fetch_ticket, Step.plan, Step.implement, Step.open_mr, Step.comment]
    assert all(s.status == StepStatus.done for s in view.steps)
    assert view.ticket.key == "HOOK-102"
    assert view.result["mr_url"].startswith("http")
    assert view.error is None
    assert n8n.calls == [("jira-get-issue", {"ticket_key": "HOOK-102"})]


async def test_token_spend_is_tracked_per_phase(skip_env, ticket):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.budget.phases["plan"].spent == 1_500
    assert view.budget.phases["implement"].spent == 4_000
    assert view.budget.spent_tokens == 5_500
    assert view.budget.cost_usd > 0


async def test_query_returns_the_same_view(skip_env, ticket):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        await start(skip_env)
        queried = await skip_env.client.get_workflow_handle(RUN_ID).query(TicketToMrWorkflow.get_view)

    assert queried.state == RunState.COMPLETED
    assert queried.budget.phases["implement"].spent == 4_000


async def test_unknown_ticket_fails_fast(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(404, "Issue does not exist", False))
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.state == RunState.FAILED
    assert view.error == {"step": "fetch_ticket", "message": "Issue does not exist"}
    assert [s.step for s in view.steps] == [Step.fetch_ticket]
    assert view.steps[0].status == StepStatus.failed
    assert len(n8n.calls) == 1


async def test_retryable_errors_stop_after_five_attempts(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(503, "n8n is down", True))
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert len(n8n.calls) == 5
```

- [ ] **Step 2: Run the tests and see them fail**

Run: `cd python && uv run pytest tests/ticket_agent -v`
Expected: collection errors, `ModuleNotFoundError: No module named 'ticket_agent'`.

- [ ] **Step 3: Implement models, budget and config**

`python/ticket_agent/models.py`:

```python
from dataclasses import dataclass, field
from enum import StrEnum


class RunState(StrEnum):
    RUNNING = "RUNNING"
    AWAITING_PLAN_APPROVAL = "AWAITING_PLAN_APPROVAL"
    AWAITING_MR_REVIEW = "AWAITING_MR_REVIEW"
    PAUSED = "PAUSED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"
    UNKNOWN = "UNKNOWN"


class Step(StrEnum):
    fetch_ticket = "fetch_ticket"
    plan = "plan"
    approve_plan = "approve_plan"
    implement = "implement"
    open_mr = "open_mr"
    review_mr = "review_mr"
    comment = "comment"


class StepStatus(StrEnum):
    pending = "pending"
    running = "running"
    retrying = "retrying"
    waiting = "waiting"
    done = "done"
    failed = "failed"


@dataclass
class RunInput:
    ticket_key: str
    preset: str


@dataclass
class TicketRef:
    key: str
    summary: str
    type: str
    priority: str


@dataclass
class StepRow:
    step: Step
    iteration: int = 1
    status: StepStatus = StepStatus.pending
    attempts: int = 0
    started_at: str | None = None
    duration_ms: int | None = None
    tokens: int = 0
    cost_usd: float = 0.0
    last_error: str | None = None


@dataclass
class PhaseBudget:
    allowance: int
    spent: int = 0


@dataclass
class Budget:
    preset: str
    total_tokens: int
    phases: dict[str, PhaseBudget]
    spent_tokens: int = 0
    cost_usd: float = 0.0


@dataclass
class RunView:
    run_id: str
    state: RunState
    budget: Budget
    ticket: TicketRef | None = None
    current_step: Step | None = None
    pause_requested: bool = False
    pause: dict | None = None
    steps: list[StepRow] = field(default_factory=list)
    gate: dict | None = None
    retry: dict | None = None
    result: dict | None = None
    error: dict | None = None
    rate: dict | None = None
    degraded: bool = False


@dataclass
class RunSummary:
    run_id: str
    ticket_key: str
    summary: str
    state: RunState
    current_step: Step | None
    spent_tokens: int
    total_tokens: int
    cost_usd: float
    started_at: str | None
    updated_at: str | None
```

`python/ticket_agent/budget.py`:

```python
from ticket_agent.models import Budget, PhaseBudget

# preset -> (plan allowance, implement allowance), in tokens
PRESETS: dict[str, tuple[int, int]] = {
    "25k": (5_000, 20_000),
    "50k": (10_000, 40_000),
    "100k": (20_000, 80_000),
}

INPUT_USD_PER_TOKEN = 3e-6
OUTPUT_USD_PER_TOKEN = 15e-6


def new_budget(preset: str) -> Budget:
    plan, implement = PRESETS[preset]
    return Budget(
        preset=preset,
        total_tokens=plan + implement,
        phases={"plan": PhaseBudget(plan), "implement": PhaseBudget(implement)},
    )


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return round(input_tokens * INPUT_USD_PER_TOKEN + output_tokens * OUTPUT_USD_PER_TOKEN, 6)
```

`python/ticket_agent/config.py`:

```python
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    temporal_address: str
    task_queue: str
    n8n_base_url: str
    integration_key: str
    stub_delay_s: float

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            temporal_address=os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"),
            task_queue=os.environ.get("TASK_QUEUE", "ticket-to-mr"),
            n8n_base_url=os.environ.get("N8N_BASE_URL", "http://n8n:5678"),
            integration_key=os.environ.get("INTEGRATION_KEY", ""),
            stub_delay_s=float(os.environ.get("STUB_DELAY_S", "1.0")),
        )
```

`python/ticket_agent/__init__.py`: empty file.

- [ ] **Step 4: Implement the activities**

`python/ticket_agent/activities.py`:

```python
import asyncio

from temporalio import activity

from n8n_integration.client import IntegrationCaller
from n8n_integration.errors import IntegrationError
from n8n_integration.temporal import to_application_error


class Activities:
    """One method per workflow step, each with its final name and result shape.

    `fetch_ticket` calls n8n. The others return canned data in the integration contract's
    shape, so a later change only swaps what happens inside a method.
    """

    def __init__(self, n8n: IntegrationCaller, stub_delay_s: float) -> None:
        self._n8n = n8n
        self._delay = stub_delay_s

    @activity.defn
    async def fetch_ticket(self, ticket_key: str) -> dict:
        try:
            return await self._n8n.call("jira-get-issue", {"ticket_key": ticket_key})
        except IntegrationError as err:
            raise to_application_error(err) from err

    @activity.defn
    async def llm_plan(self, ticket: dict, feedback: str | None, max_tokens: int) -> dict:
        await asyncio.sleep(self._delay)
        return {
            "plan_md": f"## Plan for {ticket['key']}\n1. Read the affected code\n2. Make the change\n3. Add tests",
            "confidence": 0.9,
            "usage": {"input_tokens": 900, "output_tokens": 600},
            "rate_limit": {"tokens_remaining": 100_000, "tokens_reset_at": None},
        }

    @activity.defn
    async def llm_implement(self, ticket: dict, plan_md: str, feedback: str | None, max_tokens: int) -> dict:
        await asyncio.sleep(self._delay)
        return {
            "summary": f"Implements {ticket['key']} following the approved plan.",
            "files_changed": [{"path": "src/app.py", "additions": 24, "deletions": 3}],
            "diff": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,3 +1,24 @@\n+# change\n",
            "usage": {"input_tokens": 2_400, "output_tokens": 1_600},
            "rate_limit": {"tokens_remaining": 100_000, "tokens_reset_at": None},
        }

    @activity.defn
    async def open_mr(self, run_id: str, ticket_key: str, title: str, description: str, diff: str) -> dict:
        await asyncio.sleep(self._delay)
        suffix = run_id.rsplit("-", 1)[1]
        return {
            "mr_iid": 1,
            "web_url": f"http://gitlab.mock/acme/app/-/merge_requests/1?branch=agent/{ticket_key}-{suffix}",
            "branch": f"agent/{ticket_key}-{suffix}",
        }

    @activity.defn
    async def comment_ticket(self, ticket_key: str, body: str) -> dict:
        await asyncio.sleep(self._delay)
        return {"comment_id": "stub-1"}
```

- [ ] **Step 5: Implement the workflow**

`python/ticket_agent/workflows.py`:

```python
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from ticket_agent.budget import cost_usd, new_budget
    from ticket_agent.models import RunInput, RunState, RunView, Step, StepRow, StepStatus, TicketRef

INTEGRATION_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=3),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=20),
    maximum_attempts=5,
)
INTEGRATION_TIMEOUT = timedelta(seconds=20)
LLM_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)
LLM_TIMEOUT = timedelta(seconds=60)


class _StepFailed(Exception):
    """Unwinds run() after the failure has been recorded on the view."""


@workflow.defn
class TicketToMrWorkflow:
    @workflow.init
    def __init__(self, inp: RunInput) -> None:
        self._view = RunView(
            run_id=workflow.info().workflow_id,
            state=RunState.RUNNING,
            budget=new_budget(inp.preset),
        )

    @workflow.query
    def get_view(self) -> RunView:
        return self._view

    @workflow.run
    async def run(self, inp: RunInput) -> RunView:
        view = self._view
        try:
            ticket = await self._step(Step.fetch_ticket, "fetch_ticket", inp.ticket_key)
            view.ticket = TicketRef(ticket["key"], ticket["summary"], ticket["type"], ticket["priority"])

            plan = await self._step(
                Step.plan, "llm_plan", ticket, None, self._remaining("plan"), phase="plan"
            )
            impl = await self._step(
                Step.implement, "llm_implement", ticket, plan["plan_md"], None,
                self._remaining("implement"), phase="implement",
            )
            mr = await self._step(
                Step.open_mr, "open_mr", view.run_id, ticket["key"],
                f"{ticket['key']}: {ticket['summary']}", impl["summary"], impl["diff"],
            )
            comment = await self._step(
                Step.comment, "comment_ticket", ticket["key"], f"MR opened: {mr['web_url']}"
            )
        except _StepFailed:
            return view
        view.state = RunState.COMPLETED
        view.current_step = None
        view.result = {"mr_url": mr["web_url"], "comment_id": comment["comment_id"]}
        return view

    def _remaining(self, phase: str) -> int:
        budget = self._view.budget.phases[phase]
        return budget.allowance - budget.spent

    async def _step(self, step: Step, activity: str, *args: Any, phase: str | None = None) -> dict:
        view = self._view
        started = workflow.now()
        row = StepRow(step=step, status=StepStatus.running, attempts=1, started_at=started.isoformat())
        view.steps.append(row)
        view.current_step = step
        llm = phase is not None
        try:
            result = await workflow.execute_activity(
                activity,
                args=list(args),
                result_type=dict,
                start_to_close_timeout=LLM_TIMEOUT if llm else INTEGRATION_TIMEOUT,
                retry_policy=LLM_RETRY if llm else INTEGRATION_RETRY,
            )
        except ActivityError as err:
            row.status = StepStatus.failed
            row.last_error = getattr(err.cause, "message", None) or str(err)
            view.state = RunState.FAILED
            view.error = {"step": step.value, "message": row.last_error}
            raise _StepFailed() from err
        row.status = StepStatus.done
        row.duration_ms = int((workflow.now() - started).total_seconds() * 1000)
        if phase is not None:
            self._spend(phase, result["usage"], row)
        return result

    def _spend(self, phase: str, usage: dict, row: StepRow) -> None:
        tokens = usage["input_tokens"] + usage["output_tokens"]
        cost = cost_usd(usage["input_tokens"], usage["output_tokens"])
        budget = self._view.budget
        budget.phases[phase].spent += tokens
        budget.spent_tokens += tokens
        budget.cost_usd = round(budget.cost_usd + cost, 6)
        row.tokens += tokens
        row.cost_usd = round(row.cost_usd + cost, 6)
```

- [ ] **Step 6: Implement the worker**

`python/ticket_agent/worker.py`:

```python
import asyncio
import logging

from temporalio.client import Client
from temporalio.worker import Worker

from n8n_integration.client import IntegrationCaller, IntegrationClient
from ticket_agent.activities import Activities
from ticket_agent.config import Settings
from ticket_agent.workflows import TicketToMrWorkflow


def build_worker(client: Client, n8n: IntegrationCaller, task_queue: str, stub_delay_s: float) -> Worker:
    acts = Activities(n8n, stub_delay_s)
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[TicketToMrWorkflow],
        activities=[acts.fetch_ticket, acts.llm_plan, acts.llm_implement, acts.open_mr, acts.comment_ticket],
    )


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    client = await Client.connect(settings.temporal_address)
    n8n = IntegrationClient(settings.n8n_base_url, settings.integration_key)
    logging.info("worker starting on task queue %s", settings.task_queue)
    await build_worker(client, n8n, settings.task_queue, settings.stub_delay_s).run()


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 7: Run the tests and see them pass**

Run: `cd python && uv run pytest tests/ticket_agent -v`
Expected: 12 passed (budget 5, workflow 5, plus the parametrized budget cases). If `start_time_skipping` has to download a test server the first run is slow.

- [ ] **Step 8: Commit**

```bash
git add python/ticket_agent python/tests/ticket_agent
git commit -m "feat(temporal): [no-issue] add run workflow, activities and worker"
```

---

### Task 4: Wrapper service and API

**Files:**
- Create: `python/ticket_agent/{service,api}.py`
- Create: `python/tests/ticket_agent/{test_service,test_api}.py`
- Modify: `stacks/ticket-agent/compose.yaml` (wrapper command uses the app factory)

**Interfaces:**
- Consumes: `build_worker`, `TicketToMrWorkflow`, models, `PRESETS`, `Settings`.
- Produces (service.py): `InvalidRequest(ValueError)`, `WorkerUnavailable(Exception)`, `RunService(client, task_queue, query_timeout_s: float = 3.0)` with `async start(ticket_key, preset) -> str`, `async get(run_id) -> RunView | None`, `async list() -> list[RunSummary]`.
- Produces (api.py): `create_app() -> FastAPI`. State: `app.state.service`, `app.state.key`. Endpoints `GET /healthz`, `POST /runs` (202), `GET /runs`, `GET /runs/{id}`. Errors: `400 {"error": msg}`, `403`, `404 {"error": "not_found"}`, `503 {"error": "worker_unavailable"}`.

- [ ] **Step 1: Write the failing tests**

`python/tests/ticket_agent/test_service.py`:

```python
import pytest

from n8n_integration.testing import FakeIntegrationClient
from ticket_agent.models import RunState
from ticket_agent.service import InvalidRequest, RunService, WorkerUnavailable
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow
from ticket_agent.models import RunInput

TASK_QUEUE = "service-test"


async def test_start_runs_to_completion_and_is_listed(local_env, ticket, eventually):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(local_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        service = RunService(local_env.client, TASK_QUEUE)
        run_id = await service.start("HOOK-102", "50k")
        await local_env.client.get_workflow_handle(run_id).result()

        view = await service.get(run_id)

        async def listed():
            return await service.list()

        rows = await eventually(listed)

    assert run_id.startswith("run-HOOK-102-")
    assert len(run_id.rsplit("-", 1)[1]) == 8
    assert view.state == RunState.COMPLETED
    assert rows[0].run_id == run_id
    assert rows[0].ticket_key == "HOOK-102"
    assert rows[0].summary == ticket["summary"]
    assert rows[0].state == RunState.COMPLETED
    assert rows[0].spent_tokens == 5_500
    assert rows[0].total_tokens == 50_000


async def test_two_runs_on_one_ticket_get_distinct_ids(local_env, ticket, eventually):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(local_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        service = RunService(local_env.client, TASK_QUEUE)
        first = await service.start("HOOK-102", "25k")
        second = await service.start("HOOK-102", "25k")
        for run_id in (first, second):
            await local_env.client.get_workflow_handle(run_id).result()

        async def both_listed():
            rows = await service.list()
            return rows if len(rows) == 2 else None

        rows = await eventually(both_listed)

    assert first != second
    assert {r.run_id for r in rows} == {first, second}


async def test_unknown_run_is_none(local_env):
    assert await RunService(local_env.client, TASK_QUEUE).get("run-NOPE-1-aaaaaaaa") is None


@pytest.mark.parametrize(
    ("ticket_key", "preset"),
    [("hook-102", "50k"), ("HOOK-102; x", "50k"), ("HOOK102", "50k"), ("", "50k"), ("HOOK-102", "25K"), ("HOOK-102", "")],
)
async def test_start_rejects_invalid_requests(local_env, ticket_key, preset):
    service = RunService(local_env.client, TASK_QUEUE)

    with pytest.raises(InvalidRequest):
        await service.start(ticket_key, preset)


async def test_get_without_a_worker_raises_worker_unavailable(local_env):
    run_id = "run-HOOK-102-bbbbbbbb"
    await local_env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", "50k"), id=run_id, task_queue=TASK_QUEUE
    )
    service = RunService(local_env.client, TASK_QUEUE, query_timeout_s=0.5)

    with pytest.raises(WorkerUnavailable):
        await service.get(run_id)
```

`python/tests/ticket_agent/test_api.py`:

```python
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
```

- [ ] **Step 2: Run the tests and see them fail**

Run: `cd python && uv run pytest tests/ticket_agent/test_service.py tests/ticket_agent/test_api.py -v`
Expected: `ModuleNotFoundError: No module named 'ticket_agent.service'`.

- [ ] **Step 3: Implement the service**

`python/ticket_agent/service.py`:

```python
import asyncio
import re
import uuid

from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from ticket_agent.budget import PRESETS
from ticket_agent.models import RunInput, RunState, RunSummary, RunView
from ticket_agent.workflows import TicketToMrWorkflow

_TICKET_KEY = re.compile(r"[A-Z][A-Z0-9]*-[0-9]+")


class InvalidRequest(ValueError):
    pass


class WorkerUnavailable(Exception):
    pass


class RunService:
    """Starts runs and reads their state. The wrapper API is a thin layer over this."""

    def __init__(self, client: Client, task_queue: str, query_timeout_s: float = 3.0) -> None:
        self._client = client
        self._task_queue = task_queue
        self._query_timeout_s = query_timeout_s

    async def start(self, ticket_key: str, preset: str) -> str:
        if not _TICKET_KEY.fullmatch(ticket_key):
            raise InvalidRequest("invalid ticket_key")
        if preset not in PRESETS:
            raise InvalidRequest("invalid budget_preset")
        run_id = f"run-{ticket_key}-{uuid.uuid4().hex[:8]}"
        await self._client.start_workflow(
            TicketToMrWorkflow.run, RunInput(ticket_key, preset), id=run_id, task_queue=self._task_queue
        )
        return run_id

    async def get(self, run_id: str) -> RunView | None:
        handle = self._client.get_workflow_handle(run_id)
        try:
            return await asyncio.wait_for(handle.query(TicketToMrWorkflow.get_view), self._query_timeout_s)
        except TimeoutError as err:
            raise WorkerUnavailable() from err
        except RPCError as err:
            if err.status == RPCStatusCode.NOT_FOUND:
                return None
            if err.status in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                raise WorkerUnavailable() from err
            raise

    async def list(self) -> list[RunSummary]:
        found = [
            (item.id, item.start_time, item.close_time)
            async for item in self._client.list_workflows('WorkflowType="TicketToMrWorkflow"')
        ]
        found.sort(key=lambda row: row[1], reverse=True)
        views = await asyncio.gather(*(self._safe_get(run_id) for run_id, _, _ in found))
        return [
            _summarize(run_id, view, started, closed)
            for (run_id, started, closed), view in zip(found, views, strict=True)
        ]

    async def _safe_get(self, run_id: str) -> RunView | None:
        try:
            return await self.get(run_id)
        except WorkerUnavailable:
            return None


def _summarize(run_id, view: RunView | None, started, closed) -> RunSummary:
    ticket_key = run_id.removeprefix("run-").rsplit("-", 1)[0]
    started_at = started.isoformat() if started else None
    updated_at = (closed or started).isoformat() if (closed or started) else None
    if view is None:
        return RunSummary(run_id, ticket_key, "", RunState.UNKNOWN, None, 0, 0, 0.0, started_at, updated_at)
    return RunSummary(
        run_id=run_id,
        ticket_key=ticket_key,
        summary=view.ticket.summary if view.ticket else "",
        state=view.state,
        current_step=view.current_step,
        spent_tokens=view.budget.spent_tokens,
        total_tokens=view.budget.total_tokens,
        cost_usd=view.budget.cost_usd,
        started_at=started_at,
        updated_at=updated_at,
    )
```

- [ ] **Step 4: Implement the API**

`python/ticket_agent/api.py`:

```python
import hmac
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from temporalio.client import Client

from ticket_agent.config import Settings
from ticket_agent.service import InvalidRequest, RunService, WorkerUnavailable


class StartRequest(BaseModel):
    ticket_key: str
    budget_preset: str


def require_key(request: Request, x_integration_key: str | None = Header(default=None)) -> None:
    expected = request.app.state.key
    if not expected or not x_integration_key or not hmac.compare_digest(x_integration_key, expected):
        raise HTTPException(status_code=403, detail="invalid integration key")


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = Settings.from_env()
        if not settings.integration_key:
            raise RuntimeError("INTEGRATION_KEY must be set")
        client = await Client.connect(settings.temporal_address)
        app.state.service = RunService(client, settings.task_queue)
        app.state.key = settings.integration_key
        yield

    app = FastAPI(title="ticket-agent wrapper", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"error": "invalid request body"})

    @app.exception_handler(InvalidRequest)
    async def invalid(request: Request, exc: InvalidRequest):
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.exception_handler(WorkerUnavailable)
    async def unavailable(request: Request, exc: WorkerUnavailable):
        return JSONResponse(status_code=503, content={"error": "worker_unavailable"})

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/runs", status_code=202, dependencies=[Depends(require_key)])
    async def start_run(body: StartRequest, request: Request):
        run_id = await request.app.state.service.start(body.ticket_key, body.budget_preset)
        return {"run_id": run_id}

    @app.get("/runs", dependencies=[Depends(require_key)])
    async def list_runs(request: Request):
        return await request.app.state.service.list()

    @app.get("/runs/{run_id}", dependencies=[Depends(require_key)])
    async def get_run(run_id: str, request: Request):
        view = await request.app.state.service.get(run_id)
        if view is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return view

    return app
```

- [ ] **Step 5: Run the tests and see them pass**

Run: `cd python && uv run pytest -v`
Expected: all Python tests pass (about 50). The service tests start a local Temporal dev server per test, so allow a minute.

- [ ] **Step 6: Point the compose command at the factory**

In `stacks/ticket-agent/compose.yaml` change the `wrapper` command:

```yaml
    command: uvicorn ticket_agent.api:create_app --factory --host 0.0.0.0 --port 8100
```

- [ ] **Step 7: Commit**

```bash
git add python/ticket_agent python/tests/ticket_agent stacks/ticket-agent/compose.yaml
git commit -m "feat(python): [no-issue] add run service and wrapper API"
```

---

### Task 5: Run the ticket-agent services in Docker

**Files:**
- No new files. This task proves the images build and the services start.

**Interfaces:**
- Consumes: the Dockerfile, compose file and factories from Tasks 2 to 4.
- Produces: running `mock-apis` (port 8000), `wrapper` (port 8100) and `worker` containers on the `ai-atm` network.

- [ ] **Step 1: Build and start the stack**

```bash
MAIN="$(git worktree list --porcelain | awk 'NR==1{print $2}')"
docker compose --env-file "$MAIN/stacks/ticket-agent/.env" -f stacks/ticket-agent/compose.yaml up -d --build
```

Expected: three containers created and started (`ticket-agent-wrapper-1`, `ticket-agent-worker-1`, `ticket-agent-mock-apis-1`).

- [ ] **Step 2: Check the services**

```bash
sleep 5
curl -s http://localhost:8000/healthz
curl -s http://localhost:8100/healthz
curl -s "http://localhost:8000/jira/rest/api/3/issue/HOOK-102" | jq -r '.key, .fields.summary'
KEY="$(grep '^INTEGRATION_KEY=' "$MAIN/stacks/ticket-agent/.env" | cut -d= -f2-)"
curl -s -o /dev/null -w "wrapper without key: %{http_code}\n" http://localhost:8100/runs
curl -s -w "\nwrapper with key: %{http_code}\n" -H "X-Integration-Key: $KEY" http://localhost:8100/runs
docker logs ticket-agent-worker-1 2>&1 | tail -3
```

Expected: `{"status":"ok"}` twice, `HOOK-102` and its summary, `wrapper without key: 403`, `[]` and `wrapper with key: 200`, and a worker log line `worker starting on task queue ticket-to-mr`.

- [ ] **Step 3: Start a run straight through the wrapper**

```bash
RUN="$(curl -s -X POST http://localhost:8100/runs -H "X-Integration-Key: $KEY" -H 'Content-Type: application/json' -d '{"ticket_key":"HOOK-102","budget_preset":"50k"}' | jq -r .run_id)"
echo "$RUN"
sleep 8
curl -s -H "X-Integration-Key: $KEY" "http://localhost:8100/runs/$RUN" | jq '{state, steps: [.steps[] | {step, status}]}'
```

Expected: the run reaches `FAILED` at `fetch_ticket`, because n8n has no `int-jira-get-issue` workflow yet (Task 6). The error is a retryable 404 or 503 from n8n and the run retries up to five times first, so allow about a minute for `FAILED`. Seeing the run reach the worker and call n8n proves the wiring.

- [ ] **Step 4: Commit**

Nothing to commit if no files changed. If the compose file needed a fix, commit it:

```bash
git add stacks/ticket-agent/compose.yaml
git commit -m "fix(infra): [no-issue] correct ticket-agent compose services"
```

---

### Task 6: n8n deploy tooling, the shared sub-workflow and the integration workflows

**Files:**
- Create: `scripts/lib/n8n.sh`, `scripts/deploy-workflows.sh`, `scripts/check-ticket-agent.sh`
- Modify: `scripts/smoke-test-n8n.sh` (use the shared lib)
- Create: `workflows/lib-integration-response.json`, `workflows/int-jira-get-issue.json`, `workflows/int-jira-search.json`
- Modify: `docs/superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md` (corrections)

**Interfaces:**
- Consumes: the running `mock-apis` (Task 5) and n8n env `MOCK_JIRA_URL`.
- Produces: `scripts/lib/n8n.sh` with `n8n_load_config`, `api`, `find_file`, and variables `REPO_ROOT`, `MAIN_ROOT`, `N8N_URL`.
- Produces: `./scripts/deploy-workflows.sh` which upserts and activates every file in `workflows/` (order `lib-`, `int-`, `api-`), creating the `Integration Key` credential once.
- Produces: webhooks `POST /webhook/int/jira-get-issue` (body `{ticket_key}`, returns `{key, summary, description, type, priority, labels, acceptance_criteria}`) and `POST /webhook/int/jira-search` (body `{jql?}`, returns `[{key, summary, type, priority, labels, project}]`). Both need `X-Integration-Key`.
- Produces: `scripts/check-ticket-agent.sh`, an end-to-end check that later tasks extend.

- [ ] **Step 1: Write the shared shell library**

`scripts/lib/n8n.sh`:

```bash
# Shared helpers for scripts that talk to the n8n REST API. Source it, do not run it.
#
# Config (environment variable first, then the files below):
#   N8N_URL          default http://localhost
#   N8N_API_KEY      env, or the "env" block of .claude/settings.local.json
#   INTEGRATION_KEY  env, or stacks/n8n/.env (may be empty)

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# Gitignored config lives in the main checkout, not in a git worktree.
MAIN_ROOT="$(git -C "$REPO_ROOT" worktree list --porcelain | awk 'NR==1{print $2}')"
N8N_URL="${N8N_URL:-http://localhost}"

command -v jq >/dev/null || { echo "jq is required"; exit 2; }

find_file() {
  local root
  for root in "$REPO_ROOT" "$MAIN_ROOT"; do
    [ -f "$root/$1" ] && { echo "$root/$1"; return; }
  done
}

n8n_load_config() {
  local f
  if [ -z "${N8N_API_KEY:-}" ]; then
    f="$(find_file .claude/settings.local.json)"
    [ -n "$f" ] && N8N_API_KEY="$(jq -r '.env.N8N_API_KEY // empty' "$f")"
  fi
  if [ -z "${INTEGRATION_KEY:-}" ]; then
    f="$(find_file stacks/n8n/.env)"
    [ -n "$f" ] && INTEGRATION_KEY="$(grep '^INTEGRATION_KEY=' "$f" | cut -d= -f2- || true)"
  fi
  : "${N8N_API_KEY:?N8N_API_KEY not found. Set it in the environment or in .claude/settings.local.json}"
  INTEGRATION_KEY="${INTEGRATION_KEY:-}"
}

api() { curl -s -H "X-N8N-API-KEY: $N8N_API_KEY" -H "Content-Type: application/json" "$@"; }
```

- [ ] **Step 2: Make the smoke test use the library**

In `scripts/smoke-test-n8n.sh` delete everything from the line `REPO_ROOT="$(cd ...` through the line `INTEGRATION_KEY="${INTEGRATION_KEY:-}"` (this covers the `MAIN_ROOT` line, the `N8N_URL` line, the `command -v jq` line, `find_file`, and both key-loading blocks), and delete the one-line `api() {...}` definition further down. Keep `NAME=`, `HOOK_PATH=` and `MODE=`. Put this in their place, right after `set -euo pipefail`:

```bash
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
NAME="n8n-smoke-test (temporary)"
HOOK_PATH="smoke-test"
MODE="${1:-}"
```

Then check that it still works:

Run: `./scripts/smoke-test-n8n.sh`
Expected: `All checks passed.`

- [ ] **Step 3: Write the deploy script**

`scripts/deploy-workflows.sh`:

```bash
#!/usr/bin/env bash
# deploy-workflows.sh
#
# Upserts every workflows/*.json into n8n through the REST API and activates it.
# An existing workflow (matched by name) is deactivated, updated, then reactivated,
# so an active workflow is never edited in place.
#
# Order is lib-*, int-*, api-*, so shared sub-workflows exist before their callers.
# Placeholders in the JSON are resolved at deploy time:
#   __CRED_INTEGRATION_KEY__   id of the "Integration Key" Header Auth credential
#   __WF:<name>__              id of the deployed workflow with that name
#
# The credential is created once, from INTEGRATION_KEY, and found again through the
# workflows that reference it. To rotate the key, delete the credential in the n8n
# editor and run this script again.
#
# Usage:
#   ./scripts/deploy-workflows.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${INTEGRATION_KEY:?INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"

CRED_NAME="Integration Key"
WORKFLOWS_DIR="$REPO_ROOT/workflows"

workflow_id_by_name() {
  api "$N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$1" '[.data[]? | select(.name == $n) | .id][0] // empty'
}

ensure_credential() {
  local id
  id="$(api "$N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$CRED_NAME" '[.data[]?.nodes[]? | .credentials.httpHeaderAuth? | select(.name == $n) | .id][0] // empty')"
  if [ -z "$id" ]; then
    id="$(api -X POST "$N8N_URL/api/v1/credentials" -d "$(jq -n --arg n "$CRED_NAME" --arg v "$INTEGRATION_KEY" \
      '{name: $n, type: "httpHeaderAuth", data: {name: "X-Integration-Key", value: $v}}')" | jq -r '.id // empty')"
    [ -n "$id" ] || { echo "could not create the $CRED_NAME credential" >&2; exit 1; }
    echo "  created credential \"$CRED_NAME\" ($id)" >&2
  fi
  echo "$id"
}

resolve_placeholders() {
  local text wf wid
  text="$(cat "$1")"
  text="${text//__CRED_INTEGRATION_KEY__/$CRED_ID}"
  while [[ $text =~ __WF:([a-z0-9-]+)__ ]]; do
    wf="${BASH_REMATCH[1]}"
    wid="$(workflow_id_by_name "$wf")"
    [ -n "$wid" ] || { echo "workflow $wf must be deployed before $1" >&2; exit 1; }
    text="${text//__WF:$wf__/$wid}"
  done
  printf '%s' "$text"
}

deploy_one() {
  local file="$1" name body id res
  name="$(jq -r '.name' "$file")"
  body="$(resolve_placeholders "$file" | jq -c '{name, nodes, connections, settings}')"
  id="$(workflow_id_by_name "$name")"
  if [ -n "$id" ]; then
    api -X POST "$N8N_URL/api/v1/workflows/$id/deactivate" >/dev/null
    res="$(api -X PUT "$N8N_URL/api/v1/workflows/$id" -d "$body")"
  else
    res="$(api -X POST "$N8N_URL/api/v1/workflows" -d "$body")"
  fi
  id="$(jq -r '.id // empty' <<<"$res")"
  [ -n "$id" ] || { echo "  FAILED $name: $res" >&2; exit 1; }
  if [ "$(api -X POST "$N8N_URL/api/v1/workflows/$id/activate" | jq -r '.active')" != "true" ]; then
    echo "  FAILED to activate $name ($id)" >&2
    exit 1
  fi
  echo "  deployed $name ($id)"
}

CRED_ID="$(ensure_credential)"
echo "Deploying workflows to $N8N_URL"
for prefix in lib int api; do
  for file in "$WORKFLOWS_DIR/$prefix"-*.json; do
    [ -f "$file" ] && deploy_one "$file"
  done
done
echo "Done."
```

- [ ] **Step 4: Write the shared sub-workflow**

`workflows/lib-integration-response.json`:

```json
{
  "name": "lib-integration-response",
  "nodes": [
    {
      "id": "t1",
      "name": "Trigger",
      "type": "n8n-nodes-base.executeWorkflowTrigger",
      "typeVersion": 1.1,
      "position": [0, 0],
      "parameters": { "inputSource": "passthrough" }
    },
    {
      "id": "c1",
      "name": "Shape",
      "type": "n8n-nodes-base.code",
      "typeVersion": 2,
      "position": [220, 0],
      "parameters": {
        "jsCode": "const r = $input.first().json;\nconst status = Number(r.statusCode) || 504;\nif (status < 400) {\n  return [{ json: { status: 200, body: r.mapped } }];\n}\nconst h = r.headers || {};\nconst retryAfter = Number(h['retry-after']);\nconst b = r.body || {};\nconst message = (b.errorMessages && b.errorMessages[0]) || b.message || (b.error && b.error.message) || (typeof r.error === 'string' ? r.error : '') || 'upstream error';\nconst error = { status, retryable: status === 408 || status === 429 || status >= 500, message: String(message) };\nif (retryAfter > 0) error.retry_after_s = retryAfter;\nreturn [{ json: { status, body: { error } } }];"
      }
    }
  ],
  "connections": { "Trigger": { "main": [[{ "node": "Shape", "type": "main", "index": 0 }]] } },
  "settings": { "executionOrder": "v1" }
}
```

It takes `{statusCode, headers, body, mapped, error?}` and returns `{status, body}`: the mapped success payload, or the integration error contract.

- [ ] **Step 5: Write the two integration workflows**

`workflows/int-jira-get-issue.json`:

```json
{
  "name": "int-jira-get-issue",
  "nodes": [
    {
      "id": "n1",
      "name": "Webhook",
      "type": "n8n-nodes-base.webhook",
      "typeVersion": 2,
      "position": [0, 0],
      "webhookId": "int-jira-get-issue-hook",
      "parameters": {
        "httpMethod": "POST",
        "path": "int/jira-get-issue",
        "authentication": "headerAuth",
        "responseMode": "responseNode",
        "options": {}
      },
      "credentials": { "httpHeaderAuth": { "id": "__CRED_INTEGRATION_KEY__", "name": "Integration Key" } }
    },
    {
      "id": "n2",
      "name": "Fetch issue",
      "type": "n8n-nodes-base.httpRequest",
      "typeVersion": 4.2,
      "position": [220, 0],
      "onError": "continueRegularOutput",
      "parameters": {
        "method": "GET",
        "url": "={{ $env.MOCK_JIRA_URL }}/rest/api/3/issue/{{ encodeURIComponent($json.body.ticket_key) }}",
        "options": { "timeout": 30000, "response": { "response": { "fullResponse": true, "neverError": true } } }
      }
    },
    {
      "id": "n3",
      "name": "Map",
      "type": "n8n-nodes-base.code",
      "typeVersion": 2,
      "position": [440, 0],
      "parameters": {
        "jsCode": "const r = $input.first().json;\nconst text = (n) => !n ? '' : n.type === 'text' ? n.text : (n.content || []).map(text).join(n.type === 'doc' ? '\\n' : '');\nconst out = { statusCode: r.statusCode, headers: r.headers, body: r.body, error: r.error };\nif (r.statusCode && r.statusCode < 400) {\n  const f = r.body.fields;\n  out.mapped = { key: r.body.key, summary: f.summary, description: text(f.description), type: f.issuetype.name, priority: f.priority.name, labels: f.labels || [], acceptance_criteria: f.customfield_10100 || [] };\n}\nreturn [{ json: out }];"
      }
    },
    {
      "id": "n4",
      "name": "Shape response",
      "type": "n8n-nodes-base.executeWorkflow",
      "typeVersion": 1.2,
      "position": [660, 0],
      "parameters": {
        "source": "database",
        "workflowId": { "__rl": true, "value": "__WF:lib-integration-response__", "mode": "id" },
        "mode": "once",
        "options": { "waitForSubWorkflow": true }
      }
    },
    {
      "id": "n5",
      "name": "Respond",
      "type": "n8n-nodes-base.respondToWebhook",
      "typeVersion": 1.1,
      "position": [880, 0],
      "parameters": {
        "respondWith": "json",
        "responseBody": "={{ $json.body }}",
        "options": { "responseCode": "={{ $json.status }}" }
      }
    }
  ],
  "connections": {
    "Webhook": { "main": [[{ "node": "Fetch issue", "type": "main", "index": 0 }]] },
    "Fetch issue": { "main": [[{ "node": "Map", "type": "main", "index": 0 }]] },
    "Map": { "main": [[{ "node": "Shape response", "type": "main", "index": 0 }]] },
    "Shape response": { "main": [[{ "node": "Respond", "type": "main", "index": 0 }]] }
  },
  "settings": { "executionOrder": "v1" }
}
```

`workflows/int-jira-search.json`:

```json
{
  "name": "int-jira-search",
  "nodes": [
    {
      "id": "n1",
      "name": "Webhook",
      "type": "n8n-nodes-base.webhook",
      "typeVersion": 2,
      "position": [0, 0],
      "webhookId": "int-jira-search-hook",
      "parameters": {
        "httpMethod": "POST",
        "path": "int/jira-search",
        "authentication": "headerAuth",
        "responseMode": "responseNode",
        "options": {}
      },
      "credentials": { "httpHeaderAuth": { "id": "__CRED_INTEGRATION_KEY__", "name": "Integration Key" } }
    },
    {
      "id": "n2",
      "name": "Search issues",
      "type": "n8n-nodes-base.httpRequest",
      "typeVersion": 4.2,
      "position": [220, 0],
      "onError": "continueRegularOutput",
      "parameters": {
        "method": "GET",
        "url": "={{ $env.MOCK_JIRA_URL }}/rest/api/3/search",
        "sendQuery": true,
        "queryParameters": {
          "parameters": [
            { "name": "jql", "value": "={{ $json.body.jql || 'project in (HOOK,BILL,AUTH,BUG)' }}" },
            { "name": "maxResults", "value": "100" }
          ]
        },
        "options": { "timeout": 30000, "response": { "response": { "fullResponse": true, "neverError": true } } }
      }
    },
    {
      "id": "n3",
      "name": "Map",
      "type": "n8n-nodes-base.code",
      "typeVersion": 2,
      "position": [440, 0],
      "parameters": {
        "jsCode": "const r = $input.first().json;\nconst out = { statusCode: r.statusCode, headers: r.headers, body: r.body, error: r.error };\nif (r.statusCode && r.statusCode < 400) {\n  out.mapped = r.body.issues.map((i) => ({ key: i.key, summary: i.fields.summary, type: i.fields.issuetype.name, priority: i.fields.priority.name, labels: i.fields.labels || [], project: i.fields.project.key }));\n}\nreturn [{ json: out }];"
      }
    },
    {
      "id": "n4",
      "name": "Shape response",
      "type": "n8n-nodes-base.executeWorkflow",
      "typeVersion": 1.2,
      "position": [660, 0],
      "parameters": {
        "source": "database",
        "workflowId": { "__rl": true, "value": "__WF:lib-integration-response__", "mode": "id" },
        "mode": "once",
        "options": { "waitForSubWorkflow": true }
      }
    },
    {
      "id": "n5",
      "name": "Respond",
      "type": "n8n-nodes-base.respondToWebhook",
      "typeVersion": 1.1,
      "position": [880, 0],
      "parameters": {
        "respondWith": "json",
        "responseBody": "={{ $json.body }}",
        "options": { "responseCode": "={{ $json.status }}" }
      }
    }
  ],
  "connections": {
    "Webhook": { "main": [[{ "node": "Search issues", "type": "main", "index": 0 }]] },
    "Search issues": { "main": [[{ "node": "Map", "type": "main", "index": 0 }]] },
    "Map": { "main": [[{ "node": "Shape response", "type": "main", "index": 0 }]] },
    "Shape response": { "main": [[{ "node": "Respond", "type": "main", "index": 0 }]] }
  },
  "settings": { "executionOrder": "v1" }
}
```

- [ ] **Step 6: Write the end-to-end check script (integration part)**

`scripts/check-ticket-agent.sh`:

```bash
#!/usr/bin/env bash
# check-ticket-agent.sh
#
# End-to-end check of the ticket-agent system through n8n. It needs the n8n, temporal and
# ticket-agent stacks running and the workflows deployed (./scripts/deploy-workflows.sh).
# Slice 1 covers the JIRA integration workflows, the web-facing workflows and a full run.
#
# Usage:
#   ./scripts/check-ticket-agent.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${INTEGRATION_KEY:?INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"

FAILS=0
STATUS=""
BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

# req METHOD PATH [JSON] [KEY]  ->  sets STATUS and BODY
req() {
  local method="$1" path="$2" data="${3:-}" key="${4:-}" out
  local args=(-s -w $'\n%{http_code}' -X "$method" "$N8N_URL$path" -H 'Content-Type: application/json')
  [ -n "$data" ] && args+=(-d "$data")
  [ -n "$key" ] && args+=(-H "X-Integration-Key: $key")
  out="$(curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

# check DESCRIPTION JQ_FILTER  (true when STATUS matches EXPECTED_STATUS and the filter is true on BODY)
check() {
  local desc="$1" expected="$2" filter="${3:-true}"
  if [ "$STATUS" = "$expected" ] && [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ]; then
    pass "$desc"
  else
    fail "$desc (status $STATUS, body: ${BODY:0:200})"
  fi
}

echo "ticket-agent check against $N8N_URL"

echo "integration workflows"
req POST /webhook/int/jira-get-issue '{"ticket_key":"HOOK-102"}' "$INTEGRATION_KEY"
check "jira-get-issue returns a flat ticket" 200 '.key == "HOOK-102" and (.description | contains("HMAC")) and (.acceptance_criteria | length) > 0 and .type == "Story"'
req POST /webhook/int/jira-get-issue '{"ticket_key":"BUG-404"}' "$INTEGRATION_KEY"
check "a ticket without acceptance criteria maps to an empty list" 200 '.acceptance_criteria == []'
req POST /webhook/int/jira-get-issue '{"ticket_key":"NOPE-1"}' "$INTEGRATION_KEY"
check "an unknown ticket gives a non-retryable 404 contract error" 404 '.error.retryable == false and .error.status == 404'
req POST /webhook/int/jira-get-issue '{"ticket_key":"../admin"}' "$INTEGRATION_KEY"
[ "$STATUS" != "200" ] && pass "a path-traversal key is not served (status $STATUS)" || fail "a path-traversal key returned 200"
req POST /webhook/int/jira-get-issue '{"ticket_key":"HOOK-102"}'
[ "$STATUS" = "403" ] && pass "no integration key is rejected with 403" || fail "no key returned $STATUS"
req POST /webhook/int/jira-get-issue '{"ticket_key":"HOOK-102"}' "wrong"
[ "$STATUS" = "403" ] && pass "a wrong integration key is rejected with 403" || fail "wrong key returned $STATUS"
req POST /webhook/int/jira-search '{}' "$INTEGRATION_KEY"
check "jira-search lists the 16 seeded tickets" 200 'length == 16 and (.[0] | has("key", "summary", "type", "priority", "labels", "project"))'
req POST /webhook/int/jira-search '{"jql":"project = BUG"}' "$INTEGRATION_KEY"
check "jira-search filters by project" 200 'length == 4 and all(.[]; .project == "BUG")'

echo
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
```

- [ ] **Step 7: Deploy and run the check**

```bash
chmod +x scripts/deploy-workflows.sh scripts/check-ticket-agent.sh
./scripts/deploy-workflows.sh
./scripts/check-ticket-agent.sh
```

Expected from deploy: a `created credential "Integration Key"` line, then `deployed lib-integration-response`, `deployed int-jira-get-issue`, `deployed int-jira-search`, `Done.`
Expected from the check: every line `PASS` and `All checks passed.` If `jira-get-issue` fails with a connection error, confirm n8n can reach `mock-apis`: `docker exec n8n-compose-n8n-1 wget -qO- http://mock-apis:8000/healthz`.

- [ ] **Step 8: Run the deploy twice**

Run: `./scripts/deploy-workflows.sh`
Expected: the same `deployed` lines and no new `created credential` line, which proves the upsert is idempotent. Then run `./scripts/check-ticket-agent.sh` again and expect all `PASS`.

- [ ] **Step 9: Correct the spec**

In `docs/superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md`, make these four replacements and set `updated:` in the frontmatter to today's date.

Replace `- `workflows/` - exported n8n workflows, prefixed `api-` and `int-`.` with:

```
- `workflows/` - n8n workflow JSON, prefixed `api-` (web-facing), `int-` (integrations) and `lib-` (shared sub-workflows such as `lib-integration-response`, which turns an upstream response into the integration error contract). `scripts/deploy-workflows.sh` upserts them into n8n.
```

Replace `- Workflow files: build in n8n, then export with `./scripts/export-workflows.sh` into `workflows/`, named `api-*` for web-facing workflows and `int-*` for integrations. Validate before activating, and do not edit an active workflow in place.` with:

```
- Workflow files: the JSON in `workflows/` is the source of truth, named `api-*` for web-facing workflows, `int-*` for integrations and `lib-*` for shared sub-workflows. `./scripts/deploy-workflows.sh` deactivates, updates and reactivates each one, so an active workflow is never edited in place. Edits made in the n8n editor are saved back with `./scripts/export-workflows.sh`.
```

Replace `- Webhook conventions: production URLs only, a Respond to Webhook node for explicit status codes, and an `X-Integration-Key` check on every `int-*` webhook and on every call from n8n to the wrapper.` with:

```
- Webhook conventions: production URLs only, a Respond to Webhook node for explicit status codes, and an `X-Integration-Key` check on every `int-*` webhook and on every call from n8n to the wrapper. The check is one shared Header Auth credential named `Integration Key`, set on the Webhook node of every `int-*` workflow and on the HTTP Request node of every call to the wrapper. n8n answers 403 without running the workflow when the header is missing or wrong.
```

Replace `- `api-tickets` calls `jira-search` with an Execute Workflow node, so JIRA stays known only to `int-*` workflows.` with:

```
- `api-tickets` calls `jira-search` over HTTP (`http://localhost:5678/webhook/int/jira-search`, authenticated with the same `Integration Key` credential), because a webhook workflow cannot be run by an Execute Workflow node. JIRA stays known only to `int-*` workflows.
```

- [ ] **Step 10: Commit**

```bash
git add scripts/lib scripts/deploy-workflows.sh scripts/check-ticket-agent.sh scripts/smoke-test-n8n.sh workflows docs/superpowers/specs
git commit -m "feat(n8n): [no-issue] add workflow deploy script and JIRA integration workflows"
```

---

### Task 7: Web-facing n8n workflows and the end-to-end run check

**Files:**
- Create: `workflows/api-tickets.json`, `workflows/api-runs-start.json`, `workflows/api-runs-list.json`, `workflows/api-run-get.json`
- Modify: `scripts/check-ticket-agent.sh` (add the web-facing and run checks)

**Interfaces:**
- Consumes: the wrapper (`WRAPPER_URL`), the `Integration Key` credential, `int-jira-search`.
- Produces: `GET /webhook/tickets`, `POST /webhook/runs`, `GET /webhook/runs`, `GET /webhook/run?id=` exactly as in the Global Constraints. They pass the upstream status and body through, and answer `502 {"error":"upstream_unreachable"}` when the upstream cannot be reached.

- [ ] **Step 1: Write the four workflows**

`workflows/api-tickets.json`:

```json
{
  "name": "api-tickets",
  "nodes": [
    {
      "id": "n1",
      "name": "Webhook",
      "type": "n8n-nodes-base.webhook",
      "typeVersion": 2,
      "position": [0, 0],
      "webhookId": "api-tickets-hook",
      "parameters": { "httpMethod": "GET", "path": "tickets", "responseMode": "responseNode", "options": {} }
    },
    {
      "id": "n2",
      "name": "Search tickets",
      "type": "n8n-nodes-base.httpRequest",
      "typeVersion": 4.2,
      "position": [220, 0],
      "onError": "continueRegularOutput",
      "parameters": {
        "method": "POST",
        "url": "http://localhost:5678/webhook/int/jira-search",
        "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "sendBody": true,
        "specifyBody": "json",
        "jsonBody": "={{ {} }}",
        "options": { "timeout": 30000, "response": { "response": { "fullResponse": true, "neverError": true } } }
      },
      "credentials": { "httpHeaderAuth": { "id": "__CRED_INTEGRATION_KEY__", "name": "Integration Key" } }
    },
    {
      "id": "n3",
      "name": "Respond",
      "type": "n8n-nodes-base.respondToWebhook",
      "typeVersion": 1.1,
      "position": [440, 0],
      "parameters": {
        "respondWith": "json",
        "responseBody": "={{ $json.body ?? { error: 'upstream_unreachable' } }}",
        "options": { "responseCode": "={{ $json.statusCode || 502 }}" }
      }
    }
  ],
  "connections": {
    "Webhook": { "main": [[{ "node": "Search tickets", "type": "main", "index": 0 }]] },
    "Search tickets": { "main": [[{ "node": "Respond", "type": "main", "index": 0 }]] }
  },
  "settings": { "executionOrder": "v1" }
}
```

`workflows/api-runs-start.json`:

```json
{
  "name": "api-runs-start",
  "nodes": [
    {
      "id": "n1",
      "name": "Webhook",
      "type": "n8n-nodes-base.webhook",
      "typeVersion": 2,
      "position": [0, 0],
      "webhookId": "api-runs-start-hook",
      "parameters": { "httpMethod": "POST", "path": "runs", "responseMode": "responseNode", "options": {} }
    },
    {
      "id": "n2",
      "name": "Start run",
      "type": "n8n-nodes-base.httpRequest",
      "typeVersion": 4.2,
      "position": [220, 0],
      "onError": "continueRegularOutput",
      "parameters": {
        "method": "POST",
        "url": "={{ $env.WRAPPER_URL }}/runs",
        "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "sendBody": true,
        "specifyBody": "json",
        "jsonBody": "={{ { ticket_key: $json.body.ticket_key, budget_preset: $json.body.budget_preset } }}",
        "options": { "timeout": 30000, "response": { "response": { "fullResponse": true, "neverError": true } } }
      },
      "credentials": { "httpHeaderAuth": { "id": "__CRED_INTEGRATION_KEY__", "name": "Integration Key" } }
    },
    {
      "id": "n3",
      "name": "Respond",
      "type": "n8n-nodes-base.respondToWebhook",
      "typeVersion": 1.1,
      "position": [440, 0],
      "parameters": {
        "respondWith": "json",
        "responseBody": "={{ $json.body ?? { error: 'upstream_unreachable' } }}",
        "options": { "responseCode": "={{ $json.statusCode || 502 }}" }
      }
    }
  ],
  "connections": {
    "Webhook": { "main": [[{ "node": "Start run", "type": "main", "index": 0 }]] },
    "Start run": { "main": [[{ "node": "Respond", "type": "main", "index": 0 }]] }
  },
  "settings": { "executionOrder": "v1" }
}
```

`workflows/api-runs-list.json`:

```json
{
  "name": "api-runs-list",
  "nodes": [
    {
      "id": "n1",
      "name": "Webhook",
      "type": "n8n-nodes-base.webhook",
      "typeVersion": 2,
      "position": [0, 0],
      "webhookId": "api-runs-list-hook",
      "parameters": { "httpMethod": "GET", "path": "runs", "responseMode": "responseNode", "options": {} }
    },
    {
      "id": "n2",
      "name": "List runs",
      "type": "n8n-nodes-base.httpRequest",
      "typeVersion": 4.2,
      "position": [220, 0],
      "onError": "continueRegularOutput",
      "parameters": {
        "method": "GET",
        "url": "={{ $env.WRAPPER_URL }}/runs",
        "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "options": { "timeout": 30000, "response": { "response": { "fullResponse": true, "neverError": true } } }
      },
      "credentials": { "httpHeaderAuth": { "id": "__CRED_INTEGRATION_KEY__", "name": "Integration Key" } }
    },
    {
      "id": "n3",
      "name": "Respond",
      "type": "n8n-nodes-base.respondToWebhook",
      "typeVersion": 1.1,
      "position": [440, 0],
      "parameters": {
        "respondWith": "json",
        "responseBody": "={{ $json.body ?? { error: 'upstream_unreachable' } }}",
        "options": { "responseCode": "={{ $json.statusCode || 502 }}" }
      }
    }
  ],
  "connections": {
    "Webhook": { "main": [[{ "node": "List runs", "type": "main", "index": 0 }]] },
    "List runs": { "main": [[{ "node": "Respond", "type": "main", "index": 0 }]] }
  },
  "settings": { "executionOrder": "v1" }
}
```

`workflows/api-run-get.json`:

```json
{
  "name": "api-run-get",
  "nodes": [
    {
      "id": "n1",
      "name": "Webhook",
      "type": "n8n-nodes-base.webhook",
      "typeVersion": 2,
      "position": [0, 0],
      "webhookId": "api-run-get-hook",
      "parameters": { "httpMethod": "GET", "path": "run", "responseMode": "responseNode", "options": {} }
    },
    {
      "id": "n2",
      "name": "Get run",
      "type": "n8n-nodes-base.httpRequest",
      "typeVersion": 4.2,
      "position": [220, 0],
      "onError": "continueRegularOutput",
      "parameters": {
        "method": "GET",
        "url": "={{ $env.WRAPPER_URL }}/runs/{{ encodeURIComponent($json.query.id || 'missing') }}",
        "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "options": { "timeout": 30000, "response": { "response": { "fullResponse": true, "neverError": true } } }
      },
      "credentials": { "httpHeaderAuth": { "id": "__CRED_INTEGRATION_KEY__", "name": "Integration Key" } }
    },
    {
      "id": "n3",
      "name": "Respond",
      "type": "n8n-nodes-base.respondToWebhook",
      "typeVersion": 1.1,
      "position": [440, 0],
      "parameters": {
        "respondWith": "json",
        "responseBody": "={{ $json.body ?? { error: 'upstream_unreachable' } }}",
        "options": { "responseCode": "={{ $json.statusCode || 502 }}" }
      }
    }
  ],
  "connections": {
    "Webhook": { "main": [[{ "node": "Get run", "type": "main", "index": 0 }]] },
    "Get run": { "main": [[{ "node": "Respond", "type": "main", "index": 0 }]] }
  },
  "settings": { "executionOrder": "v1" }
}
```

- [ ] **Step 2: Extend the check script**

In `scripts/check-ticket-agent.sh`, insert this block immediately before the final `echo` / `if [ "$FAILS" -eq 0 ]` lines:

```bash
echo "web-facing workflows"
req GET /webhook/tickets
check "GET /webhook/tickets lists 16 tickets" 200 'length == 16'
req POST /webhook/runs '{"ticket_key":"hook-102","budget_preset":"50k"}'
check "a lowercase ticket key is a 400" 400 '.error == "invalid ticket_key"'
req POST /webhook/runs '{"ticket_key":"HOOK-102","budget_preset":"25K"}'
check "an unknown preset is a 400" 400 '.error == "invalid budget_preset"'
req GET "/webhook/run?id=run-NOPE-1-aaaaaaaa"
check "an unknown run is a 404" 404 '.error == "not_found"'

echo "a full run"
req POST /webhook/runs '{"ticket_key":"HOOK-102","budget_preset":"50k"}'
check "POST /webhook/runs returns 202 and a run id" 202 '.run_id | startswith("run-HOOK-102-")'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
STATE=""
for _ in $(seq 1 60); do
  req GET "/webhook/run?id=$RUN_ID"
  STATE="$(jq -r '.state // empty' <<<"$BODY")"
  [ "$STATE" = "COMPLETED" ] || [ "$STATE" = "FAILED" ] && break
  sleep 1
done
check "the run completes" 200 '.state == "COMPLETED" and .result.mr_url != null'
check "all five steps are done" 200 '[.steps[].step] == ["fetch_ticket","plan","implement","open_mr","comment"] and all(.steps[]; .status == "done")'
check "tokens were counted per phase" 200 '.budget.spent_tokens == 5500 and .budget.phases.plan.spent == 1500 and .budget.phases.implement.spent == 4000'
check "the ticket is on the view" 200 '.ticket.key == "HOOK-102"'
req GET /webhook/runs
if jq -e --arg id "$RUN_ID" 'any(.[]; .run_id == $id)' <<<"$BODY" >/dev/null; then pass "the run is in the list"; else fail "the run is missing from the list: ${BODY:0:200}"; fi

echo "a run that fails"
req POST /webhook/runs '{"ticket_key":"NOPE-1","budget_preset":"25k"}'
BAD_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
echo "  (an unknown ticket fails fast; this takes a few seconds)"
for _ in $(seq 1 30); do
  req GET "/webhook/run?id=$BAD_ID"
  [ "$(jq -r '.state // empty' <<<"$BODY")" = "FAILED" ] && break
  sleep 1
done
check "an unknown ticket ends FAILED with a readable error" 200 '.state == "FAILED" and .error.step == "fetch_ticket" and (.error.message | length) > 0'
```

- [ ] **Step 3: Deploy and run the whole check**

```bash
./scripts/deploy-workflows.sh
./scripts/check-ticket-agent.sh
```

Expected: every line `PASS` and `All checks passed.` The full run takes about five seconds (stub delay 1s per step).
If `GET /webhook/run` returns 502, n8n cannot reach the wrapper: confirm `docker exec n8n-compose-n8n-1 printenv WRAPPER_URL` is `http://wrapper:8100` and the wrapper container is up.

- [ ] **Step 4: Commit**

```bash
git add workflows scripts/check-ticket-agent.sh
git commit -m "feat(n8n): [no-issue] add web-facing workflows and end-to-end run check"
```

---

### Task 8: Web app scaffold, theme and typed API client

**Files:**
- Create: the Vite app in `web/` (scaffold), then `web/vite.config.ts`, `web/tsconfig.app.json`, `web/src/{index.css,main.tsx,App.tsx}`, `web/src/lib/{types,api,theme,utils}.ts`, `web/src/lib/{api,theme}.test.ts`, `web/src/components/ThemeToggle.tsx`, `web/src/components/ui/{button,card}.tsx`, `web/src/test/setup.ts`
- Modify: `.claude/rules/git-conventions.md` (add `web` to the context list), `.gitignore` if needed

**Interfaces:**
- Produces (types.ts): `RunState`, `Step`, `StepStatus`, `StepRow`, `PhaseBudget`, `Budget`, `RunView`, `RunSummary`, `Ticket`, `Preset`, `PRESETS: Record<Preset, {plan, implement, total}>`.
- Produces (api.ts): `ApiError(status, body)`, `api.tickets()`, `api.startRun(ticketKey, preset)`, `api.runs()`, `api.run(id)`.
- Produces (theme.ts): `ThemeMode`, `readMode()`, `applyMode(mode)`.
- Produces: tokens as CSS variables and Tailwind colour names `background, foreground, card, muted, muted-foreground, border, primary, primary-foreground, ring, s-run, s-wait, s-pause, s-retry, s-budget, s-fail, s-cancel, s-done`.

- [ ] **Step 1: Scaffold and install**

```bash
npm create vite@latest web -- --template react-ts
cd web
npm install
npm install react-router-dom @tanstack/react-query lucide-react clsx tailwind-merge class-variance-authority
npm install -D tailwindcss @tailwindcss/vite vitest jsdom @testing-library/react @testing-library/jest-dom @testing-library/user-event @types/node
rm -f src/App.css src/assets/react.svg public/vite.svg
```

If the scaffold asks to install or start the dev server, decline.

- [ ] **Step 2: Write the configuration**

`web/vite.config.ts`:

```ts
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, 'src') } },
  server: { port: 5173, proxy: { '/webhook': 'http://localhost' } },
  test: { environment: 'jsdom', setupFiles: ['./src/test/setup.ts'], globals: true, css: false },
})
```

`web/tsconfig.app.json` (replace the whole file):

```json
{
  "compilerOptions": {
    "tsBuildInfoFile": "./node_modules/.tmp/tsconfig.app.tsbuildinfo",
    "target": "ES2022",
    "useDefineForClassFields": true,
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "types": ["vite/client", "vitest/globals", "@testing-library/jest-dom"],
    "skipLibCheck": true,
    "moduleResolution": "bundler",
    "allowImportingTsExtensions": true,
    "verbatimModuleSyntax": true,
    "moduleDetection": "force",
    "noEmit": true,
    "jsx": "react-jsx",
    "strict": true,
    "noUnusedLocals": true,
    "noUnusedParameters": true,
    "noFallthroughCasesInSwitch": true,
    "baseUrl": ".",
    "paths": { "@/*": ["src/*"] }
  },
  "include": ["src"]
}
```

In `web/package.json` set the scripts to:

```json
"scripts": {
  "dev": "vite",
  "build": "tsc -b && vite build",
  "test": "vitest run",
  "preview": "vite preview"
}
```

`web/src/test/setup.ts`:

```ts
import '@testing-library/jest-dom/vitest'
```

- [ ] **Step 3: Write the failing tests**

`web/src/lib/api.test.ts`:

```ts
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from './api'

afterEach(() => vi.restoreAllMocks())

function respond(status: number, body: string) {
  return vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(body, { status }))
}

describe('api', () => {
  it('parses JSON on success', async () => {
    respond(200, '[{"key":"HOOK-102"}]')

    expect(await api.tickets()).toEqual([{ key: 'HOOK-102' }])
  })

  it('throws an ApiError with the status and parsed body', async () => {
    respond(429, '{"error":"rate_cap"}')

    const error = await api.runs().catch((e) => e)

    expect(error).toBeInstanceOf(ApiError)
    expect(error.status).toBe(429)
    expect(error.body).toEqual({ error: 'rate_cap' })
  })

  it('keeps a non-JSON error body as text', async () => {
    respond(504, '<html>Gateway Timeout</html>')

    const error = await api.runs().catch((e) => e)

    expect(error.status).toBe(504)
    expect(error.body).toBe('<html>Gateway Timeout</html>')
  })

  it('posts the run request as JSON', async () => {
    const spy = respond(202, '{"run_id":"run-HOOK-102-aaaaaaaa"}')

    const result = await api.startRun('HOOK-102', '50k')

    expect(result.run_id).toBe('run-HOOK-102-aaaaaaaa')
    const [url, init] = spy.mock.calls[0]
    expect(url).toBe('/webhook/runs')
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({ ticket_key: 'HOOK-102', budget_preset: '50k' })
  })

  it('encodes the run id in the query', async () => {
    const spy = respond(200, '{}')

    await api.run('run-HOOK-102-aaaaaaaa')

    expect(spy.mock.calls[0][0]).toBe('/webhook/run?id=run-HOOK-102-aaaaaaaa')
  })
})
```

`web/src/lib/theme.test.ts`:

```ts
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { applyMode, readMode } from './theme'

function mockPrefersLight(light: boolean) {
  vi.stubGlobal('matchMedia', () => ({ matches: light }))
}

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('light')
})

describe('theme', () => {
  it('defaults to system', () => {
    expect(readMode()).toBe('system')
  })

  it('light adds the light class and dark removes it', () => {
    applyMode('light')
    expect(document.documentElement.classList.contains('light')).toBe(true)

    applyMode('dark')
    expect(document.documentElement.classList.contains('light')).toBe(false)
  })

  it('system follows the OS preference', () => {
    mockPrefersLight(true)
    applyMode('system')
    expect(document.documentElement.classList.contains('light')).toBe(true)

    mockPrefersLight(false)
    applyMode('system')
    expect(document.documentElement.classList.contains('light')).toBe(false)
  })

  it('remembers the chosen mode', () => {
    applyMode('light')

    expect(readMode()).toBe('light')
  })
})
```

- [ ] **Step 4: Run the tests and see them fail**

Run: `cd web && npm test`
Expected: FAIL, `Failed to resolve import "./api"` and `"./theme"`.

- [ ] **Step 5: Implement types, client and theme**

`web/src/lib/types.ts`:

```ts
export type RunState =
  | 'RUNNING' | 'AWAITING_PLAN_APPROVAL' | 'AWAITING_MR_REVIEW' | 'PAUSED'
  | 'BUDGET_EXCEEDED' | 'FAILED' | 'CANCELLED' | 'COMPLETED' | 'UNKNOWN'

export type Step =
  | 'fetch_ticket' | 'plan' | 'approve_plan' | 'implement' | 'open_mr' | 'review_mr' | 'comment'

export type StepStatus = 'pending' | 'running' | 'retrying' | 'waiting' | 'done' | 'failed'

export interface StepRow {
  step: Step
  iteration: number
  status: StepStatus
  attempts: number
  started_at: string | null
  duration_ms: number | null
  tokens: number
  cost_usd: number
  last_error: string | null
}

export interface PhaseBudget { allowance: number; spent: number }

export interface Budget {
  preset: string
  total_tokens: number
  spent_tokens: number
  cost_usd: number
  phases: { plan: PhaseBudget; implement: PhaseBudget }
}

export interface RunView {
  run_id: string
  state: RunState
  budget: Budget
  ticket: { key: string; summary: string; type: string; priority: string } | null
  current_step: Step | null
  pause_requested: boolean
  pause: { reason: 'user' | 'rate_limit'; resume_after?: string } | null
  steps: StepRow[]
  gate: Record<string, unknown> | null
  retry: { step: Step; attempt: number; max_attempts: number; last_error: string; next_retry_at: string } | null
  result: { mr_url: string; comment_id: string } | null
  error: { step: Step; message: string } | null
  rate: { used: number; cap: number; llm_blocked_until: string | null } | null
  degraded: boolean
}

export interface RunSummary {
  run_id: string
  ticket_key: string
  summary: string
  state: RunState
  current_step: Step | null
  spent_tokens: number
  total_tokens: number
  cost_usd: number
  started_at: string | null
  updated_at: string | null
}

export interface Ticket {
  key: string
  summary: string
  type: string
  priority: string
  labels: string[]
  project: string
}

export type Preset = '25k' | '50k' | '100k'

export const PRESETS: Record<Preset, { plan: number; implement: number; total: number }> = {
  '25k': { plan: 5_000, implement: 20_000, total: 25_000 },
  '50k': { plan: 10_000, implement: 40_000, total: 50_000 },
  '100k': { plan: 20_000, implement: 80_000, total: 100_000 },
}
```

`web/src/lib/api.ts`:

```ts
import type { Preset, RunSummary, RunView, Ticket } from './types'

export class ApiError extends Error {
  constructor(public status: number, public body: unknown) {
    super(`request failed with status ${status}`)
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...init })
  const text = await response.text()
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = text
    }
  }
  if (!response.ok) throw new ApiError(response.status, body)
  return body as T
}

export const api = {
  tickets: () => request<Ticket[]>('/webhook/tickets'),
  startRun: (ticketKey: string, preset: Preset) =>
    request<{ run_id: string }>('/webhook/runs', {
      method: 'POST',
      body: JSON.stringify({ ticket_key: ticketKey, budget_preset: preset }),
    }),
  runs: () => request<RunSummary[]>('/webhook/runs'),
  run: (id: string) => request<RunView>(`/webhook/run?id=${encodeURIComponent(id)}`),
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as { error?: string | { message?: string } } | string | null
    if (typeof body === 'string') return body.slice(0, 200)
    if (typeof body?.error === 'string') return body.error
    if (body?.error?.message) return body.error.message
    return `The server answered ${error.status}`
  }
  return error instanceof Error ? error.message : 'Something went wrong'
}
```

`web/src/lib/theme.ts`:

```ts
export type ThemeMode = 'system' | 'dark' | 'light'

const KEY = 'theme-mode'

export function readMode(): ThemeMode {
  try {
    const value = localStorage.getItem(KEY)
    if (value === 'dark' || value === 'light' || value === 'system') return value
  } catch {
    // storage can be unavailable (private windows); fall back to the system mode
  }
  return 'system'
}

export function applyMode(mode: ThemeMode): void {
  try {
    localStorage.setItem(KEY, mode)
  } catch {
    // storage can be unavailable; the mode still applies for this page view
  }
  const light = mode === 'light' || (mode === 'system' && window.matchMedia('(prefers-color-scheme: light)').matches)
  document.documentElement.classList.toggle('light', light)
}
```

`web/src/lib/utils.ts`:

```ts
import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
```

- [ ] **Step 6: Run the tests and see them pass**

Run: `cd web && npm test`
Expected: 9 passed (5 api, 4 theme).

- [ ] **Step 7: Write the theme CSS and base components**

`web/src/index.css`:

```css
@import "tailwindcss";

:root {
  --bg: #0b0e14;
  --card: #10141c;
  --fg: #d6deeb;
  --mut: #7d8aa0;
  --bd: #222a38;
  --mutbg: #171d28;
  --pri: #3ddc97;
  --prifg: #04130c;
  --ring: #3ddc97;
  --r: 4px;
  --rb: 3px;
  --nav: #0d1118;

  --s-run: #4cc9f0;
  --s-wait: #ffb703;
  --s-pause: #8b95a7;
  --s-retry: #fb8500;
  --s-budget: #c77dff;
  --s-fail: #ff5d73;
  --s-cancel: #8b95a7;
  --s-done: #3ddc97;
  --warnbar: #ffb703;
}

.light {
  --bg: #f4f6f9;
  --card: #ffffff;
  --fg: #162033;
  --mut: #5d6b82;
  --bd: #d9dfe9;
  --mutbg: #eaeef4;
  --pri: #0f9d62;
  --prifg: #ffffff;
  --ring: #0f9d62;
  --nav: #ffffff;

  --s-run: #0b79b0;
  --s-wait: #b26a00;
  --s-pause: #5d6b82;
  --s-retry: #c2570a;
  --s-budget: #7b3fc4;
  --s-fail: #d1213a;
  --s-cancel: #5d6b82;
  --s-done: #0f8a55;
  --warnbar: #b26a00;
}

@theme inline {
  --color-background: var(--bg);
  --color-foreground: var(--fg);
  --color-card: var(--card);
  --color-muted: var(--mutbg);
  --color-muted-foreground: var(--mut);
  --color-border: var(--bd);
  --color-primary: var(--pri);
  --color-primary-foreground: var(--prifg);
  --color-ring: var(--ring);
  --color-nav: var(--nav);
  --color-s-run: var(--s-run);
  --color-s-wait: var(--s-wait);
  --color-s-pause: var(--s-pause);
  --color-s-retry: var(--s-retry);
  --color-s-budget: var(--s-budget);
  --color-s-fail: var(--s-fail);
  --color-s-cancel: var(--s-cancel);
  --color-s-done: var(--s-done);
  --radius-sm: var(--r);
  --radius-md: var(--r);
  --radius-lg: var(--r);
  --font-sans: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --font-mono: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
}

html {
  color-scheme: dark;
}

html.light {
  color-scheme: light;
}

body {
  margin: 0;
  background: var(--bg);
  color: var(--fg);
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.45;
  font-variant-numeric: tabular-nums;
}

* {
  border-color: var(--bd);
}

.label {
  font-size: 11px;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--mut);
}
```

`web/src/components/ui/button.tsx`:

```tsx
import { cva, type VariantProps } from 'class-variance-authority'
import type { ButtonHTMLAttributes } from 'react'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  'inline-flex h-7 items-center justify-center gap-1.5 rounded-md border px-3 text-[11px] font-semibold uppercase tracking-[0.04em] transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default: 'border-primary bg-primary text-primary-foreground hover:opacity-90',
        outline: 'border-border bg-card text-foreground hover:bg-muted',
        ghost: 'border-transparent bg-transparent text-foreground hover:bg-muted',
      },
    },
    defaultVariants: { variant: 'default' },
  },
)

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {}

export function Button({ className, variant, ...props }: ButtonProps) {
  return <button className={cn(buttonVariants({ variant }), className)} {...props} />
}
```

`web/src/components/ui/card.tsx`:

```tsx
import type { HTMLAttributes } from 'react'
import { cn } from '@/lib/utils'

export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('rounded-lg border border-border bg-card', className)} {...props} />
}

export function CardHeader({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('flex items-center justify-between gap-2 border-b border-border px-4 py-2.5', className)} {...props} />
}

export function CardTitle({ className, ...props }: HTMLAttributes<HTMLHeadingElement>) {
  return <h2 className={cn('label', className)} {...props} />
}

export function CardContent({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn('p-4', className)} {...props} />
}
```

`web/src/components/ThemeToggle.tsx`:

```tsx
import { useState } from 'react'
import { applyMode, readMode, type ThemeMode } from '@/lib/theme'
import { Button } from '@/components/ui/button'

const NEXT: Record<ThemeMode, ThemeMode> = { system: 'dark', dark: 'light', light: 'system' }

export function ThemeToggle() {
  const [mode, setMode] = useState<ThemeMode>(readMode)

  return (
    <Button
      variant="ghost"
      aria-label={`Colour mode: ${mode}. Click to change.`}
      onClick={() => {
        const next = NEXT[mode]
        applyMode(next)
        setMode(next)
      }}
    >
      {mode}
    </Button>
  )
}
```

`web/src/App.tsx` (placeholder routes, replaced in Tasks 10 and 11):

```tsx
import { Link, Outlet, Route, Routes } from 'react-router-dom'
import { ThemeToggle } from '@/components/ThemeToggle'

function Layout() {
  return (
    <div className="min-h-screen">
      <header className="flex items-center justify-between border-b border-border bg-nav px-6 py-2.5">
        <Link to="/" className="font-bold">
          <span className="text-primary">&gt;_</span> Ticket-to-MR
        </Link>
        <ThemeToggle />
      </header>
      <main className="mx-auto max-w-6xl p-6">
        <Outlet />
      </main>
    </div>
  )
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<p>Start screen</p>} />
        <Route path="runs/:id" element={<p>Run screen</p>} />
      </Route>
    </Routes>
  )
}
```

`web/src/main.tsx`:

```tsx
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { AppRoutes } from './App'
import { applyMode, readMode } from './lib/theme'
import './index.css'

applyMode(readMode())

const queryClient = new QueryClient()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
```

Also set `<title>Ticket-to-MR agent</title>` in `web/index.html`.

- [ ] **Step 8: Build, add `web` to the commit contexts, and commit**

Run: `cd web && npm run build`
Expected: `tsc` passes and `vite build` writes `dist/`.

Add `web` to the `<context>` list in `.claude/rules/git-conventions.md`: change ``... `n8n`, `temporal`, `python`, `mcp`, `skills`, `docs`, `infra`.`` to ``... `n8n`, `temporal`, `python`, `web`, `mcp`, `skills`, `docs`, `infra`.``

```bash
git add web .claude/rules/git-conventions.md
git commit -m "feat(web): [no-issue] scaffold the web app with theme tokens and typed API client"
```

---

### Task 9: State badge, step timeline and meter components

**Files:**
- Create: `web/src/components/{StateBadge,StepTimeline,Meter}.tsx`, `web/src/components/{StateBadge,StepTimeline}.test.tsx`, `web/src/test/fixtures.ts`

**Interfaces:**
- Consumes: `RunState`, `StepRow`, `Step` types, theme tokens.
- Produces: `badgeFor(state, retrying?) -> {label, token, icon}`, `StateBadge({state, retrying?})`, `formatDuration(ms | null) -> string`, `StepTimeline({steps, current?})`, `Meter({label, value, max, format?})`, and fixtures `runView(overrides?)`, `stepRow(overrides?)`.

- [ ] **Step 1: Write the fixtures and the failing tests**

`web/src/test/fixtures.ts`:

```ts
import type { RunView, StepRow } from '@/lib/types'

export function stepRow(overrides: Partial<StepRow> = {}): StepRow {
  return {
    step: 'fetch_ticket',
    iteration: 1,
    status: 'done',
    attempts: 1,
    started_at: '2026-10-10T12:00:00Z',
    duration_ms: 2100,
    tokens: 0,
    cost_usd: 0,
    last_error: null,
    ...overrides,
  }
}

export function runView(overrides: Partial<RunView> = {}): RunView {
  return {
    run_id: 'run-HOOK-102-aaaaaaaa',
    state: 'COMPLETED',
    budget: {
      preset: '50k',
      total_tokens: 50_000,
      spent_tokens: 5_500,
      cost_usd: 0.0305,
      phases: { plan: { allowance: 10_000, spent: 1_500 }, implement: { allowance: 40_000, spent: 4_000 } },
    },
    ticket: { key: 'HOOK-102', summary: 'Sign webhook payloads with HMAC-SHA256', type: 'Story', priority: 'Medium' },
    current_step: null,
    pause_requested: false,
    pause: null,
    steps: [
      stepRow({ step: 'fetch_ticket' }),
      stepRow({ step: 'plan', duration_ms: 1000, tokens: 1_500 }),
      stepRow({ step: 'implement', duration_ms: 1000, tokens: 4_000 }),
      stepRow({ step: 'open_mr', duration_ms: 1000 }),
      stepRow({ step: 'comment', duration_ms: 1000 }),
    ],
    gate: null,
    retry: null,
    result: { mr_url: 'http://gitlab.mock/acme/app/-/merge_requests/1', comment_id: 'stub-1' },
    error: null,
    rate: null,
    degraded: false,
    ...overrides,
  }
}
```

`web/src/components/StateBadge.test.tsx`:

```tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { RunState } from '@/lib/types'
import { badgeFor, StateBadge } from './StateBadge'

describe('badgeFor', () => {
  it.each<[RunState, boolean, string, string]>([
    ['RUNNING', false, 'Running', '--s-run'],
    ['RUNNING', true, 'Retrying', '--s-retry'],
    ['AWAITING_PLAN_APPROVAL', false, 'Waiting for approval', '--s-wait'],
    ['AWAITING_MR_REVIEW', false, 'Waiting for approval', '--s-wait'],
    ['PAUSED', false, 'Paused', '--s-pause'],
    ['BUDGET_EXCEEDED', false, 'Budget exceeded', '--s-budget'],
    ['FAILED', false, 'Failed', '--s-fail'],
    ['CANCELLED', false, 'Cancelled', '--s-cancel'],
    ['COMPLETED', false, 'Completed', '--s-done'],
    ['UNKNOWN', false, 'Offline', '--s-cancel'],
  ])('%s (retrying=%s) is %s using %s', (state, retrying, label, token) => {
    const spec = badgeFor(state, retrying)

    expect(spec.label).toBe(label)
    expect(spec.token).toBe(token)
  })
})

describe('StateBadge', () => {
  it('renders the label as text, so colour is never the only signal', () => {
    render(<StateBadge state="FAILED" />)

    expect(screen.getByText('Failed')).toBeInTheDocument()
  })

  it('only shows Retrying for a running run', () => {
    render(<StateBadge state="COMPLETED" retrying />)

    expect(screen.getByText('Completed')).toBeInTheDocument()
  })
})
```

`web/src/components/StepTimeline.test.tsx`:

```tsx
import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { stepRow } from '@/test/fixtures'
import { formatDuration, StepTimeline } from './StepTimeline'

describe('formatDuration', () => {
  it.each([
    [null, ''],
    [450, '450ms'],
    [2100, '2.1s'],
    [14000, '14.0s'],
  ])('%s is %s', (ms, expected) => {
    expect(formatDuration(ms)).toBe(expected)
  })
})

describe('StepTimeline', () => {
  it('lists steps with readable names and durations', () => {
    render(
      <StepTimeline
        steps={[stepRow({ step: 'fetch_ticket', duration_ms: 2100 }), stepRow({ step: 'open_mr', status: 'running', duration_ms: null })]}
        current="open_mr"
      />,
    )

    const items = within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]).toHaveTextContent('Fetch ticket')
    expect(items[0]).toHaveTextContent('2.1s')
    expect(items[1]).toHaveTextContent('Open MR')
  })

  it('marks the running step as current', () => {
    render(<StepTimeline steps={[stepRow({ step: 'plan', status: 'running', duration_ms: null })]} current="plan" />)

    expect(screen.getByRole('listitem')).toHaveAttribute('aria-current', 'step')
  })

  it('shows retries and a repeated iteration', () => {
    render(<StepTimeline steps={[stepRow({ step: 'plan', iteration: 2, attempts: 3 })]} current={null} />)

    expect(screen.getByRole('listitem')).toHaveTextContent('Plan #2')
    expect(screen.getByRole('listitem')).toHaveTextContent('2 retries')
  })

  it('shows the error of a failed step', () => {
    render(<StepTimeline steps={[stepRow({ status: 'failed', last_error: 'Issue does not exist' })]} current={null} />)

    expect(screen.getByRole('listitem')).toHaveTextContent('Issue does not exist')
  })
})
```

- [ ] **Step 2: Run the tests and see them fail**

Run: `cd web && npm test`
Expected: FAIL, cannot resolve `./StateBadge` and `./StepTimeline`.

- [ ] **Step 3: Implement the components**

`web/src/components/StateBadge.tsx`:

```tsx
import { Ban, CheckCircle2, CircleDollarSign, Hourglass, Loader, Pause, RefreshCw, WifiOff, XCircle, type LucideIcon } from 'lucide-react'
import type { RunState } from '@/lib/types'

export interface BadgeSpec {
  label: string
  token: string
  icon: LucideIcon
}

export function badgeFor(state: RunState, retrying = false): BadgeSpec {
  if (state === 'RUNNING' && retrying) return { label: 'Retrying', token: '--s-retry', icon: RefreshCw }
  switch (state) {
    case 'RUNNING':
      return { label: 'Running', token: '--s-run', icon: Loader }
    case 'AWAITING_PLAN_APPROVAL':
    case 'AWAITING_MR_REVIEW':
      return { label: 'Waiting for approval', token: '--s-wait', icon: Hourglass }
    case 'PAUSED':
      return { label: 'Paused', token: '--s-pause', icon: Pause }
    case 'BUDGET_EXCEEDED':
      return { label: 'Budget exceeded', token: '--s-budget', icon: CircleDollarSign }
    case 'FAILED':
      return { label: 'Failed', token: '--s-fail', icon: XCircle }
    case 'CANCELLED':
      return { label: 'Cancelled', token: '--s-cancel', icon: Ban }
    case 'COMPLETED':
      return { label: 'Completed', token: '--s-done', icon: CheckCircle2 }
    case 'UNKNOWN':
      return { label: 'Offline', token: '--s-cancel', icon: WifiOff }
  }
}

export function StateBadge({ state, retrying }: { state: RunState; retrying?: boolean }) {
  const { label, token, icon: Icon } = badgeFor(state, retrying)

  return (
    <span
      className="inline-flex h-[22px] items-center gap-1.5 rounded-[3px] border px-2 text-[10.5px] font-bold uppercase tracking-[0.04em]"
      style={{
        color: `var(${token})`,
        borderColor: `color-mix(in srgb, var(${token}) 40%, transparent)`,
        background: `color-mix(in srgb, var(${token}) 12%, transparent)`,
      }}
    >
      <Icon size={12} aria-hidden="true" />
      {label}
    </span>
  )
}
```

`web/src/components/StepTimeline.tsx`:

```tsx
import { CheckCircle2, Circle, Loader, XCircle } from 'lucide-react'
import type { Step, StepRow } from '@/lib/types'
import { cn } from '@/lib/utils'

const LABELS: Record<Step, string> = {
  fetch_ticket: 'Fetch ticket',
  plan: 'Plan',
  approve_plan: 'Approve plan',
  implement: 'Implement',
  open_mr: 'Open MR',
  review_mr: 'Review MR',
  comment: 'Comment',
}

export function formatDuration(ms: number | null): string {
  if (ms === null) return ''
  return ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`
}

function StatusIcon({ status }: { status: StepRow['status'] }) {
  if (status === 'done') return <CheckCircle2 size={14} className="text-s-done" aria-hidden="true" />
  if (status === 'failed') return <XCircle size={14} className="text-s-fail" aria-hidden="true" />
  if (status === 'running' || status === 'retrying') return <Loader size={14} className="animate-spin text-s-run" aria-hidden="true" />
  return <Circle size={14} className="text-muted-foreground" aria-hidden="true" />
}

export function StepTimeline({ steps, current }: { steps: StepRow[]; current?: Step | null }) {
  return (
    <ol aria-label="Steps" className="flex flex-col gap-0.5">
      {steps.map((row) => {
        const isCurrent = row.step === current && (row.status === 'running' || row.status === 'retrying')
        const retries = row.attempts - 1
        return (
          <li
            key={`${row.step}-${row.iteration}`}
            aria-current={isCurrent ? 'step' : undefined}
            className={cn('grid grid-cols-[18px_minmax(0,1fr)] gap-2 px-2 py-2', isCurrent && 'border-l-2 border-s-wait bg-s-wait/10')}
          >
            <StatusIcon status={row.status} />
            <div className="min-w-0">
              <div className="flex justify-between gap-2">
                <span className="font-semibold">
                  {LABELS[row.step]}
                  {row.iteration > 1 ? ` #${row.iteration}` : ''}
                </span>
                <span className="text-muted-foreground">{formatDuration(row.duration_ms)}</span>
              </div>
              <div className="text-[11px] text-muted-foreground">
                {retries > 0 ? `${retries} ${retries === 1 ? 'retry' : 'retries'}` : ''}
                {row.tokens > 0 ? `${retries > 0 ? ' · ' : ''}${row.tokens.toLocaleString()} tokens` : ''}
              </div>
              {row.last_error ? <div className="break-words text-[11px] text-s-fail">{row.last_error}</div> : null}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
```

`web/src/components/Meter.tsx`:

```tsx
export function Meter({
  label,
  value,
  max,
  format = (n: number) => n.toLocaleString(),
}: {
  label: string
  value: number
  max: number
  format?: (n: number) => string
}) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0
  return (
    <div>
      <div className="mb-1 flex justify-between">
        <span className="label">{label}</span>
        <span>
          {format(value)} / {format(max)}
        </span>
      </div>
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={value}
        className="h-[7px] overflow-hidden rounded-[3px] bg-muted"
      >
        <div className="h-full bg-primary" style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}
```

- [ ] **Step 4: Run the tests and see them pass**

Run: `cd web && npm test`
Expected: all pass (the earlier 9 plus 18 here).

- [ ] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat(web): [no-issue] add state badge, step timeline and meter components"
```

---

### Task 10: Start screen

**Files:**
- Create: `web/src/lib/queries.ts`, `web/src/features/start/StartPage.tsx`, `web/src/features/start/StartPage.test.tsx`, `web/src/test/render.tsx`
- Modify: `web/src/App.tsx` (use `StartPage`)

**Interfaces:**
- Consumes: `api`, `errorMessage`, `PRESETS`, `Ticket`, `Preset`, UI components.
- Produces (queries.ts): `useTickets()`, `useStartRun()` (mutation taking `{ticketKey, preset}`), `useRun(id)`, `isTerminal(state)`.
- Produces: `StartPage` (tickets grouped by project with radio inputs, preset radios showing the split, a Start button disabled until both are chosen), and the test helper `renderAt(path)`.

- [ ] **Step 1: Write the test helper and the failing tests**

`web/src/test/render.tsx`:

```tsx
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AppRoutes } from '@/App'

export function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
```

`web/src/features/start/StartPage.test.tsx`:

```tsx
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/lib/api'
import type { Ticket } from '@/lib/types'
import { runView } from '@/test/fixtures'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  return { ...actual, api: { tickets: vi.fn(), startRun: vi.fn(), runs: vi.fn(), run: vi.fn() } }
})

const tickets: Ticket[] = [
  { key: 'HOOK-102', summary: 'Sign webhook payloads', type: 'Story', priority: 'Medium', labels: [], project: 'HOOK' },
  { key: 'BILL-203', summary: 'Add a currency field', type: 'Task', priority: 'Low', labels: [], project: 'BILL' },
]

beforeEach(() => {
  vi.mocked(api.tickets).mockResolvedValue(tickets)
})

describe('StartPage', () => {
  it('groups tickets by project', async () => {
    renderAt('/')

    expect(await screen.findByRole('group', { name: 'HOOK' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'BILL' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeInTheDocument()
  })

  it('keeps Start disabled until a ticket and a preset are chosen', async () => {
    const user = userEvent.setup()
    renderAt('/')
    const start = await screen.findByRole('button', { name: /start run/i })
    expect(start).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: /HOOK-102/ }))
    expect(start).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: /50k/ }))
    expect(start).toBeEnabled()
  })

  it('shows the plan and implement split of the chosen preset', async () => {
    const user = userEvent.setup()
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /25k/ }))

    expect(screen.getByText(/Plan 5,000/)).toBeInTheDocument()
    expect(screen.getByText(/Implement 20,000/)).toBeInTheDocument()
  })

  it('starts the run and opens its page', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockResolvedValue({ run_id: 'run-HOOK-102-aaaaaaaa' })
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /50k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    await waitFor(() => expect(api.startRun).toHaveBeenCalledWith('HOOK-102', '50k'))
    expect(await screen.findByText('run-HOOK-102-aaaaaaaa')).toBeInTheDocument()
  })

  it('keeps the selection and shows the error when starting fails', async () => {
    const user = userEvent.setup()
    vi.mocked(api.startRun).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/')

    await user.click(await screen.findByRole('radio', { name: /HOOK-102/ }))
    await user.click(screen.getByRole('radio', { name: /50k/ }))
    await user.click(screen.getByRole('button', { name: /start run/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('worker_unavailable')
    expect(screen.getByRole('radio', { name: /HOOK-102/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /50k/ })).toBeChecked()
  })

  it('explains when the tickets cannot be loaded', async () => {
    vi.mocked(api.tickets).mockRejectedValue(new ApiError(502, { error: 'upstream_unreachable' }))
    renderAt('/')

    expect(await screen.findByRole('alert')).toHaveTextContent('upstream_unreachable')
  })
})
```

The fourth test navigates to the run page, which is built in Task 11. Until then it fails at the last assertion. Step 4 below makes the first, second, third, fifth and sixth pass; the fourth passes after Task 11 (see Task 11 Step 5).

- [ ] **Step 2: Run the tests and see them fail**

Run: `cd web && npm test -- StartPage`
Expected: FAIL, cannot resolve `@/features/start/StartPage` used through `App`.

- [ ] **Step 3: Implement the queries and the page**

`web/src/lib/queries.ts`:

```ts
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { Preset, RunState } from './types'

const TERMINAL: RunState[] = ['FAILED', 'CANCELLED', 'COMPLETED']

export function isTerminal(state: RunState): boolean {
  return TERMINAL.includes(state)
}

export function useTickets() {
  return useQuery({ queryKey: ['tickets'], queryFn: api.tickets })
}

export function useStartRun() {
  return useMutation({
    mutationFn: ({ ticketKey, preset }: { ticketKey: string; preset: Preset }) => api.startRun(ticketKey, preset),
  })
}

export function useRun(id: string) {
  return useQuery({
    queryKey: ['run', id],
    queryFn: () => api.run(id),
    refetchInterval: (query) => (query.state.data && isTerminal(query.state.data.state) ? false : 2000),
  })
}
```

`web/src/features/start/StartPage.tsx`:

```tsx
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { errorMessage } from '@/lib/api'
import { useStartRun, useTickets } from '@/lib/queries'
import { PRESETS, type Preset, type Ticket } from '@/lib/types'

function groupByProject(tickets: Ticket[]): [string, Ticket[]][] {
  const groups = new Map<string, Ticket[]>()
  for (const ticket of tickets) groups.set(ticket.project, [...(groups.get(ticket.project) ?? []), ticket])
  return [...groups.entries()]
}

export function StartPage() {
  const tickets = useTickets()
  const start = useStartRun()
  const navigate = useNavigate()
  const [ticketKey, setTicketKey] = useState<string | null>(null)
  const [preset, setPreset] = useState<Preset | null>(null)
  const groups = useMemo(() => groupByProject(tickets.data ?? []), [tickets.data])
  const canStart = ticketKey !== null && preset !== null && !start.isPending

  function onStart() {
    if (ticketKey === null || preset === null) return
    start.mutate({ ticketKey, preset }, { onSuccess: ({ run_id }) => navigate(`/runs/${run_id}`) })
  }

  return (
    <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_320px]">
      <Card>
        <CardHeader>
          <CardTitle>Pick a ticket</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {tickets.isPending ? <p className="text-muted-foreground">Loading tickets...</p> : null}
          {tickets.isError ? (
            <p role="alert" className="text-s-fail">
              Could not load tickets: {errorMessage(tickets.error)}
            </p>
          ) : null}
          {groups.map(([project, items]) => (
            <fieldset key={project} aria-label={project} className="flex flex-col gap-1">
              <legend className="label mb-1">{project}</legend>
              {items.map((ticket) => (
                <label
                  key={ticket.key}
                  className="grid cursor-pointer grid-cols-[16px_88px_minmax(0,1fr)_auto] items-center gap-2 rounded-md border border-transparent px-2 py-1.5 hover:bg-muted has-[:checked]:border-primary has-[:checked]:bg-muted"
                >
                  <input
                    type="radio"
                    name="ticket"
                    value={ticket.key}
                    checked={ticketKey === ticket.key}
                    onChange={() => setTicketKey(ticket.key)}
                    className="accent-primary"
                  />
                  <span className="font-semibold">{ticket.key}</span>
                  <span className="truncate">{ticket.summary}</span>
                  <span className="text-[11px] text-muted-foreground">
                    {ticket.type} · {ticket.priority}
                  </span>
                </label>
              ))}
            </fieldset>
          ))}
        </CardContent>
      </Card>

      <Card className="h-fit md:sticky md:top-6">
        <CardHeader>
          <CardTitle>Budget</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <fieldset aria-label="Budget preset" className="flex flex-col gap-1.5">
            {(Object.keys(PRESETS) as Preset[]).map((key) => (
              <label
                key={key}
                className="flex cursor-pointer items-center justify-between gap-2 rounded-md border border-border px-3 py-2 hover:bg-muted has-[:checked]:border-primary"
              >
                <span className="flex items-center gap-2">
                  <input
                    type="radio"
                    name="preset"
                    value={key}
                    checked={preset === key}
                    onChange={() => setPreset(key)}
                    className="accent-primary"
                  />
                  {key} tokens
                </span>
              </label>
            ))}
          </fieldset>
          {preset ? (
            <p className="text-[11px] text-muted-foreground">
              Total {PRESETS[preset].total.toLocaleString()} · Plan {PRESETS[preset].plan.toLocaleString()} · Implement{' '}
              {PRESETS[preset].implement.toLocaleString()}
            </p>
          ) : (
            <p className="text-[11px] text-muted-foreground">Choose a budget to enable Start.</p>
          )}
          {start.isError ? (
            <p role="alert" className="text-s-fail">
              Could not start the run: {errorMessage(start.error)}
            </p>
          ) : null}
          <Button onClick={onStart} disabled={!canStart}>
            {start.isPending ? 'Starting...' : 'Start run'}
          </Button>
        </CardContent>
      </Card>
    </div>
  )
}
```

In `web/src/App.tsx` replace the index route element and import the page:

```tsx
import { StartPage } from '@/features/start/StartPage'
```

```tsx
        <Route index element={<StartPage />} />
```

- [ ] **Step 4: Run the tests**

Run: `cd web && npm test -- StartPage`
Expected: 5 passed and 1 failed. The failing one is `starts the run and opens its page`, which needs the run page from Task 11.

The test expects the text `run-HOOK-102-aaaaaaaa`. Task 11 renders the run id on the run page.

- [ ] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat(web): [no-issue] add the start screen with ticket and budget selection"
```

---

### Task 11: Run screen, routing and the browser check

**Files:**
- Create: `web/src/features/run/RunPage.tsx`, `web/src/features/run/RunPage.test.tsx`
- Modify: `web/src/App.tsx` (use `RunPage`)

**Interfaces:**
- Consumes: `useRun`, `isTerminal`, `StateBadge`, `StepTimeline`, `Meter`, `runView` fixture, `renderAt`.
- Produces: `RunPage` at `/runs/:id`: header with ticket and run id, state badge, a Refresh button, a timeline rail (240px) and a main column with budget meters, the MR link on completion and the error on failure.

- [ ] **Step 1: Write the failing tests**

`web/src/features/run/RunPage.test.tsx`:

```tsx
import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/lib/api'
import { isTerminal } from '@/lib/queries'
import { runView, stepRow } from '@/test/fixtures'
import { renderAt } from '@/test/render'

vi.mock('@/lib/api', async (importActual) => {
  const actual = await importActual<typeof import('@/lib/api')>()
  return { ...actual, api: { tickets: vi.fn(), startRun: vi.fn(), runs: vi.fn(), run: vi.fn() } }
})

beforeEach(() => vi.mocked(api.run).mockReset())

describe('RunPage', () => {
  it('renders a completed run', async () => {
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByText('HOOK-102')).toBeInTheDocument()
    expect(screen.getByText('Sign webhook payloads with HMAC-SHA256')).toBeInTheDocument()
    expect(screen.getByText('run-HOOK-102-aaaaaaaa')).toBeInTheDocument()
    expect(screen.getByText('Completed')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem')).toHaveLength(5)
    expect(screen.getByRole('link', { name: /merge request/i })).toHaveAttribute('href', 'http://gitlab.mock/acme/app/-/merge_requests/1')
    expect(screen.getByRole('progressbar', { name: 'Tokens' })).toHaveAttribute('aria-valuenow', '5500')
  })

  it('renders a run without a ticket yet', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({ state: 'RUNNING', ticket: null, result: null, steps: [stepRow({ status: 'running', duration_ms: null })], current_step: 'fetch_ticket' }),
    )
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByText('Running')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /merge request/i })).not.toBeInTheDocument()
  })

  it('shows the failing step and message', async () => {
    vi.mocked(api.run).mockResolvedValue(
      runView({
        state: 'FAILED',
        result: null,
        steps: [stepRow({ status: 'failed', last_error: 'Issue does not exist' })],
        error: { step: 'fetch_ticket', message: 'Issue does not exist' },
      }),
    )
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByText('Failed')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('fetch_ticket')
    expect(screen.getByRole('alert')).toHaveTextContent('Issue does not exist')
  })

  it('says when the run does not exist', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(404, { error: 'not_found' }))
    renderAt('/runs/run-NOPE-1-aaaaaaaa')

    expect(await screen.findByRole('alert')).toHaveTextContent('not found')
  })

  it('says when the worker is offline', async () => {
    vi.mocked(api.run).mockRejectedValue(new ApiError(503, { error: 'worker_unavailable' }))
    renderAt('/runs/run-HOOK-102-aaaaaaaa')

    expect(await screen.findByRole('alert')).toHaveTextContent('worker_unavailable')
  })

  it('refreshes on demand', async () => {
    const user = userEvent.setup()
    vi.mocked(api.run).mockResolvedValue(runView())
    renderAt('/runs/run-HOOK-102-aaaaaaaa')
    await screen.findByText('Completed')
    const calls = vi.mocked(api.run).mock.calls.length

    await user.click(screen.getByRole('button', { name: /refresh/i }))

    await vi.waitFor(() => expect(vi.mocked(api.run).mock.calls.length).toBeGreaterThan(calls))
  })
})

describe('isTerminal', () => {
  it.each([
    ['COMPLETED', true],
    ['FAILED', true],
    ['CANCELLED', true],
    ['RUNNING', false],
    ['AWAITING_PLAN_APPROVAL', false],
    ['PAUSED', false],
    ['UNKNOWN', false],
  ] as const)('%s is %s', (state, expected) => {
    expect(isTerminal(state)).toBe(expected)
  })
})
```

Add `within` to the first import: `import { screen, within } from '@testing-library/react'`.

- [ ] **Step 2: Run the tests and see them fail**

Run: `cd web && npm test -- RunPage`
Expected: FAIL, the run route renders the placeholder text, so `findByText('HOOK-102')` times out.

- [ ] **Step 3: Implement the page**

`web/src/features/run/RunPage.tsx`:

```tsx
import { RefreshCw } from 'lucide-react'
import { useParams } from 'react-router-dom'
import { Meter } from '@/components/Meter'
import { StateBadge } from '@/components/StateBadge'
import { StepTimeline } from '@/components/StepTimeline'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { ApiError, errorMessage } from '@/lib/api'
import { useRun } from '@/lib/queries'

export function RunPage() {
  const { id = '' } = useParams()
  const run = useRun(id)

  if (run.isPending) return <p className="text-muted-foreground">Loading run...</p>

  if (run.isError) {
    const notFound = run.error instanceof ApiError && run.error.status === 404
    return (
      <p role="alert" className="text-s-fail">
        {notFound ? `Run ${id} was not found.` : `Could not load the run: ${errorMessage(run.error)}`}
      </p>
    )
  }

  const view = run.data
  const retrying = view.state === 'RUNNING' && view.retry !== null

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-[15px] font-bold">{view.ticket?.key ?? 'Starting...'}</h1>
            <StateBadge state={view.state} retrying={retrying} />
          </div>
          <p className="truncate">{view.ticket?.summary}</p>
          <p className="text-[11px] text-muted-foreground">{view.run_id}</p>
        </div>
        <Button variant="outline" onClick={() => run.refetch()} disabled={run.isFetching}>
          <RefreshCw size={12} aria-hidden="true" />
          Refresh
        </Button>
      </div>

      <div className="grid gap-6 md:grid-cols-[240px_minmax(0,1fr)]">
        <Card className="h-fit">
          <CardHeader>
            <CardTitle>Steps</CardTitle>
          </CardHeader>
          <CardContent className="p-2">
            <StepTimeline steps={view.steps} current={view.current_step} />
          </CardContent>
        </Card>

        <div className="flex flex-col gap-6">
          {view.error ? (
            <div role="alert" className="rounded-lg border border-s-fail bg-s-fail/10 p-4 text-s-fail">
              Failed at {view.error.step}: {view.error.message}
            </div>
          ) : null}

          {view.result ? (
            <Card>
              <CardHeader>
                <CardTitle>Result</CardTitle>
              </CardHeader>
              <CardContent>
                <a href={view.result.mr_url} target="_blank" rel="noreferrer" className="text-primary underline">
                  Open the merge request
                </a>
              </CardContent>
            </Card>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle>Budget</CardTitle>
              <span className="text-[11px] text-muted-foreground">${view.budget.cost_usd.toFixed(4)}</span>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <Meter label="Tokens" value={view.budget.spent_tokens} max={view.budget.total_tokens} />
              <Meter label="Plan" value={view.budget.phases.plan.spent} max={view.budget.phases.plan.allowance} />
              <Meter label="Implement" value={view.budget.phases.implement.spent} max={view.budget.phases.implement.allowance} />
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
```

In `web/src/App.tsx` import and use it:

```tsx
import { RunPage } from '@/features/run/RunPage'
```

```tsx
        <Route path="runs/:id" element={<RunPage />} />
```

- [ ] **Step 4: Run all web tests and the build**

Run: `cd web && npm test && npm run build`
Expected: every test passes, including `starts the run and opens its page` from Task 10, and the build succeeds.

- [ ] **Step 5: Check it in a real browser**

```bash
cd web && npm run dev
```

In a second terminal, with the n8n, temporal and ticket-agent stacks running and workflows deployed, open `http://localhost:5173`.

Expected, in order:
1. The Start screen shows 16 tickets in four groups, a Budget panel, and a disabled Start run button.
2. Choose `HOOK-102` and `50k`: the panel shows `Total 50,000 · Plan 10,000 · Implement 40,000` and Start enables.
3. Press Start: the page moves to `/runs/run-HOOK-102-...`, shows `Running`, then the steps tick off one by one about a second apart, the token meters climb, and the state ends as `Completed` with an `Open the merge request` link.
4. Choose a different ticket such as `BUG-404` and run it: it also completes (no acceptance criteria).
5. Open `http://localhost:5173/runs/run-NOPE-1-aaaaaaaa`: an alert says the run was not found.
6. Stop the worker (`docker stop ticket-agent-worker-1`) and reload a run page: the alert says `worker_unavailable` within a few seconds. Start it again with `docker start ticket-agent-worker-1`.
7. Click the colour toggle: it cycles system, dark, light, and the light palette from `docs/design/ui-theme.md` applies without layout shifts.

Look closely at spacing, alignment and overflow, and fix anything that looks off before committing.

- [ ] **Step 6: Commit**

```bash
git add web/src
git commit -m "feat(web): [no-issue] add the run screen with polling, meters and result"
```

---

### Task 12: Documentation and final verification

**Files:**
- Modify: `docs/dev-env-setup.md`

**Interfaces:**
- Consumes: everything above.
- Produces: a documented way to bring the whole system up and verify it.

- [ ] **Step 1: Document the system**

In `docs/dev-env-setup.md`, after the "## 2. Temporal stack" section add:

````markdown
## 3. Ticket-agent stack

Runs the mock APIs, the Temporal worker and the wrapper API.
It needs the shared network and an `INTEGRATION_KEY` that matches `stacks/n8n/.env`.

```bash
docker network create ai-atm                      # once
cp stacks/ticket-agent/.env.example stacks/ticket-agent/.env   # then set INTEGRATION_KEY
docker compose -f stacks/ticket-agent/compose.yaml up -d --build
./scripts/deploy-workflows.sh                      # n8n workflows from workflows/
./scripts/check-ticket-agent.sh                    # end-to-end check through n8n
```

## 4. Web app

```bash
cd web
npm install
npm run dev        # http://localhost:5173, proxies /webhook to http://localhost
npm test
```
````

In the "Ready check" block add the line `./scripts/check-ticket-agent.sh                      # All checks passed.`

- [ ] **Step 2: Run everything**

```bash
cd python && uv run pytest && cd ..
cd web && npm test && npm run build && cd ..
./scripts/smoke-test-n8n.sh
./scripts/check-ticket-agent.sh
```

Expected: every suite passes, both scripts end with `All checks passed.`

- [ ] **Step 3: Check the stack survives a restart**

```bash
docker restart ticket-agent-worker-1 ticket-agent-wrapper-1 ticket-agent-mock-apis-1
sleep 8
./scripts/check-ticket-agent.sh
```

Expected: `All checks passed.` The mock data and Temporal history persist across the restart.

- [ ] **Step 4: Check the durability promise once by hand**

```bash
MAIN="$(git worktree list --porcelain | awk 'NR==1{print $2}')"
KEY="$(grep '^INTEGRATION_KEY=' "$MAIN/stacks/ticket-agent/.env" | cut -d= -f2-)"
docker stop ticket-agent-worker-1
curl -s -X POST http://localhost/webhook/runs -H 'Content-Type: application/json' -d '{"ticket_key":"HOOK-101","budget_preset":"25k"}'
docker start ticket-agent-worker-1
```

Expected: the start returns `202` with a run id even while the worker is down, and after the worker restarts the run completes. Confirm with `curl -s "http://localhost/webhook/run?id=<run_id>" | jq .state`, which ends as `"COMPLETED"`.

- [ ] **Step 5: Commit**

```bash
git add docs/dev-env-setup.md
git commit -m "docs(docs): [no-issue] document the ticket-agent stack, web app and checks"
```

---

## Self-review

**Spec coverage (slice 1 of the spec):**
- Shared network, wrapper, worker, minimal mock: Tasks 2 to 5 (network and compose services already exist from earlier commits).
- n8n `runs`, `run`, `tickets` workflows: Tasks 6 and 7.
- A workflow with stub steps: Task 3.
- A bare SPA with start and status: Tasks 8 to 11.
- Contract 1 paths `GET /webhook/tickets`, `POST /webhook/runs`, `GET /webhook/runs`, `GET /webhook/run?id=`: Task 7. The `rate` and `dev/*` endpoints are slice 3.
- Contract 2 wrapper routes `/runs`, `/runs/{id}`: Task 4. `GET /rate` and `GET /runs/active` are slice 3.
- Contract 3 shapes: `models.py` and `types.ts` carry the full `RunView`, with later fields defaulted.
- Contract 5 activity names and shapes: `Activities` has all five with final signatures.
- Not in this slice, by design: gates, signals and `act` (slice 2), budgets gating, rate limiter, LLM guard, retries overlay, pause, cancel, Dev drawer (slice 3), seed polish and narrow layout (slice 4).
- Spec corrections found while planning (Header Auth credential, HTTP instead of Execute Workflow for `api-tickets`, `lib-` workflows, deploy script): Task 6 Step 9.

**Placeholder scan:** no `TBD`, `TODO` or "similar to Task N". Every code step has the code.

**Type consistency:** `RunView`, `StepRow`, `Budget`, `PhaseBudget`, `RunSummary` fields match between `models.py` and `types.ts`. Activity names (`fetch_ticket`, `llm_plan`, `llm_implement`, `open_mr`, `comment_ticket`) match between `workflows.py`, `activities.py` and `worker.py`. `RunService` method names (`start`, `get`, `list`) match between `service.py`, `api.py` and the fakes. n8n paths match between workflow JSON, `IntegrationClient` and the check script. The `Integration Key` credential name matches between `deploy-workflows.sh` and every workflow file.

**Review Focus:** each of the six items has a named owning test above.

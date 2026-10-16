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
    assert response.json()["errorMessages"] == [
        "Issue does not exist or you do not have permission to see it."
    ]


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

    assert client.post("/_admin/reset").json() == {"status": "reset", "tickets": 16, "issues": 16}
    assert client.get("/jira/rest/api/3/issue/HOOK-101").status_code == 200


def test_health(client):
    assert client.get("/healthz").json() == {"status": "ok"}

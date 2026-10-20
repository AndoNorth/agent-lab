import pytest
from fastapi.testclient import TestClient

from mock_apis.app import create_app
from mock_apis.jira import parse_labels, parse_projects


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

    assert body["total"] == 19
    assert len(body["issues"]) == 19


def test_search_filters_by_project(client):
    body = client.get("/jira/rest/api/3/search", params={"jql": "project in (HOOK, BILL)"}).json()

    assert {i["fields"]["project"]["key"] for i in body["issues"]} == {"HOOK", "BILL"}
    assert body["total"] == 10


@pytest.mark.parametrize(
    ("jql", "expected"),
    [
        ("", None),
        ("project = HOOK", ["HOOK"]),
        ("project in (HOOK,BILL)", ["HOOK", "BILL"]),
        ("project in (HOOK, BILL) ORDER BY key", ["HOOK", "BILL"]),
        ("project = bug and type = Bug", ["BUG"]),
        ("status = Open", None),
        ('(project in (HOOK,BILL)) AND labels = "x" ORDER BY key ASC', ["HOOK", "BILL"]),
    ],
)
def test_parse_projects(jql, expected):
    assert parse_projects(jql) == expected


LIVE_KEYS = {"HOOK-102", "BILL-203", "AUTH-303", "BUG-401", "BUG-403", "BUG-404"}
# Labelled tickets a person has already moved on: Done, Rejected and In Progress.
MOVED_ON = {"HOOK-901", "BILL-901", "AUTH-901"}


def test_the_tickets_of_the_live_seeds_carry_the_sandbox_label_and_the_others_do_not(client):
    body = client.get("/jira/rest/api/3/search").json()

    labelled = {i["key"] for i in body["issues"] if "aiatm-sandbox" in i["fields"]["labels"]}
    assert labelled == LIVE_KEYS | MOVED_ON
    assert "webhooks" in client.get("/jira/rest/api/3/issue/HOOK-102").json()["fields"]["labels"]


def test_search_filters_by_label_and_project_together(client):
    jql = '(project in (HOOK, BILL, AUTH, BUG)) AND labels = "aiatm-sandbox" ORDER BY key ASC'

    body = client.get("/jira/rest/api/3/search", params={"jql": jql}).json()

    assert {i["key"] for i in body["issues"]} == LIVE_KEYS | MOVED_ON
    assert (
        client.get("/jira/rest/api/3/search", params={"jql": 'labels = "nope"'}).json()["issues"]
        == []
    )
    narrowed = client.get(
        "/jira/rest/api/3/search", params={"jql": 'project = HOOK AND labels = "aiatm-sandbox"'}
    )
    assert [i["key"] for i in narrowed.json()["issues"]] == ["HOOK-102", "HOOK-901"]


@pytest.mark.parametrize(
    ("jql", "expected"),
    [
        ("", None),
        ("project = HOOK", None),
        ('labels = "aiatm-sandbox"', ["aiatm-sandbox"]),
        ("labels = x AND project = HOOK", ["x"]),
        ('labels in ("a b", c) ORDER BY key', ["a b", "c"]),
        ('(project in (A,B)) AND labels = "x" ORDER BY key ASC', ["x"]),
    ],
)
def test_parse_labels(jql, expected):
    assert parse_labels(jql) == expected


def test_reset_restores_the_seed(client):
    client.app.state.db.delete_for_test("HOOK-101")
    assert client.get("/jira/rest/api/3/issue/HOOK-101").status_code == 404

    assert client.post("/_admin/reset").json() == {"status": "reset", "tickets": 16, "issues": 16}
    assert client.get("/jira/rest/api/3/issue/HOOK-101").status_code == 200


def test_health(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def issue_keys(client, jql):
    return [
        i["key"]
        for i in client.get("/jira/rest/api/3/search", params={"jql": jql}).json()["issues"]
    ]


def test_a_ticket_has_a_team_a_status_and_the_moved_on_ones_are_not_to_do(client):
    done = client.get("/jira/rest/api/3/issue/HOOK-901").json()["fields"]
    seeded = client.get("/jira/rest/api/3/issue/AUTH-303").json()["fields"]

    assert done["status"]["name"] == "Done"
    assert seeded["status"]["name"] == "To Do"
    assert seeded["customfield_10001"]["name"] == "Infrastructure"
    assert done["customfield_10001"]["name"] == "Backend"


def test_search_filters_by_team_status_and_sprint(client):
    backend = 'cf[10001] = "mock-team-backend"'

    assert set(issue_keys(client, f"project = HOOK AND ({backend})")) == {
        "HOOK-101",
        "HOOK-102",
        "HOOK-103",
        "HOOK-104",
        "HOOK-901",
    }
    assert issue_keys(client, 'project = HOOK AND status in ("Done", "Rejected")') == ["HOOK-901"]
    assert issue_keys(client, 'labels = "aiatm-sandbox" AND status in ("In Progress")') == [
        "AUTH-901"
    ]
    assert issue_keys(client, "project = HOOK AND (sprint in openSprints())") == [
        "HOOK-101",
        "HOOK-102",
    ]
    assert "HOOK-102" not in issue_keys(client, "project = HOOK AND (sprint is EMPTY)")

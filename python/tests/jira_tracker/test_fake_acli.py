import json

import pytest
from fastapi.testclient import TestClient

from jira_tracker import fake_acli
from mock_apis.app import create_app

JQL = '(project in (HOOK, BILL, AUTH, BUG)) AND labels = "aiatm-sandbox" ORDER BY key ASC'


@pytest.fixture
def mock_jira(tmp_path, monkeypatch):
    """The fake acli reading the mock JIRA in process, so the test needs no server."""
    app = TestClient(create_app(str(tmp_path / "mock.db")))
    monkeypatch.setattr(
        fake_acli, "_get", lambda url: app.get(url.removeprefix("http://mock-apis:8000")).json()
    )


def test_view_prints_the_work_item(mock_jira, capsys):
    fake_acli.main(["jira", "workitem", "view", "HOOK-102", "--json", "--fields", "summary"])

    item = json.loads(capsys.readouterr().out)
    assert item["key"] == "HOOK-102" and "aiatm-sandbox" in item["fields"]["labels"]


def test_search_prints_the_labelled_work_items_as_a_list(mock_jira, capsys):
    fake_acli.main(["jira", "workitem", "search", "--jql", JQL, "--json", "--limit", "50"])

    keys = [i["key"] for i in json.loads(capsys.readouterr().out)]
    assert keys == [
        "AUTH-303",
        "AUTH-901",
        "BILL-203",
        "BILL-901",
        "BUG-401",
        "BUG-403",
        "BUG-404",
        "HOOK-102",
        "HOOK-901",
    ]


def test_search_by_the_dispatch_status_leaves_out_what_a_person_moved_on(mock_jira, capsys):
    jql = JQL.replace(" ORDER BY", ' AND status in ("To Do") ORDER BY')
    fake_acli.main(["jira", "workitem", "search", "--jql", jql, "--json", "--limit", "50"])

    keys = [i["key"] for i in json.loads(capsys.readouterr().out)]
    assert keys == ["AUTH-303", "BILL-203", "BUG-401", "BUG-403", "BUG-404", "HOOK-102"]


@pytest.mark.parametrize(
    "argv",
    [
        ["jira", "workitem", "create", "--summary", "x"],
        ["jira", "workitem", "transition", "--key", "HOOK-102"],
    ],
)
def test_it_has_no_write_command(mock_jira, argv):
    with pytest.raises(SystemExit, match="not an allowed read command"):
        fake_acli.main(argv)

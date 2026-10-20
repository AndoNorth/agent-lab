import pytest
from fastapi.testclient import TestClient

from jira_tracker.acli import AcliError
from jira_tracker.mapping import adf_to_markdown, criteria_from_text
from jira_tracker.tracker import JiraTracker, scoped_jql
from local_backend.app import create_app

from .conftest import BASE_JQL, KEY, StubAcli, adf, issue, scope


def post(client, name, **body):
    return client.post(f"/{name}", json=body)


def test_get_issue_is_the_neutral_ticket(client):
    ticket = post(client, "tracker-get-issue", ticket_id="STX-1").json()

    assert ticket == {
        "id": "STX-1",
        "key": "STX-1",
        "title": "Title of STX-1",
        "body": "Body of STX-1",
        "url": "https://example.atlassian.net/browse/STX-1",
        "status": None,
        "labels": ["aiatm-sandbox", "backend"],
        "acceptance_criteria": [],
        "type": "Story",
        "priority": "High",
        "project": "STX",
        "read_only": True,
    }


@pytest.mark.parametrize("priority", [{"name": "Not Set"}, {}, None])
def test_a_priority_that_is_not_set_is_left_out_of_the_ticket(priority):
    stub = StubAcli({"STX-7": issue("STX-7", ["aiatm-sandbox"], priority=priority)})
    tracker = JiraTracker(stub, scope())  # type: ignore[arg-type]

    assert "priority" not in tracker.get_issue("STX-7")
    assert "priority" not in tracker.list_issues("ready", 10)[0]


def test_a_ticket_without_the_sandbox_label_is_out_of_play(client, acli):
    reply = post(client, "tracker-get-issue", ticket_id="STX-2")

    assert reply.status_code == 404
    assert reply.json()["error"]["retryable"] is False
    assert "aiatm-sandbox" in reply.json()["error"]["message"]


def test_listing_returns_only_the_labelled_tickets_without_a_body(client, acli):
    rows = post(client, "tracker-list-issues", status="ready", limit=10).json()

    assert [r["id"] for r in rows] == ["STX-1", "STX-3"]
    assert all("body" not in r and "acceptance_criteria" not in r for r in rows)
    assert all(r["read_only"] is True for r in rows)


def test_listing_is_scoped_by_the_base_jql_and_always_by_the_label(client, acli):
    post(client, "tracker-list-issues", status="ready", limit=7)

    (call,) = acli.calls
    assert call[:3] == ("jira", "workitem", "search")
    assert call[call.index("--jql") + 1] == (
        f'({BASE_JQL}) AND labels = "aiatm-sandbox" AND status in ("To Do") ORDER BY key ASC'
    )
    assert call[call.index("--limit") + 1] == "7"


def test_a_loosened_query_still_lists_only_labelled_tickets(client, acli):
    acli.search_output = {"issues": [issue("STX-9", ["other"]), issue("STX-1", ["aiatm-sandbox"])]}

    rows = post(client, "tracker-list-issues", status="ready").json()

    assert [r["id"] for r in rows] == ["STX-1"]


@pytest.mark.parametrize("status", ["running", "needs-input", "in-review", "done", "failed"])
def test_the_agent_holds_no_status_in_jira_so_no_other_status_lists_anything(client, acli, status):
    assert post(client, "tracker-list-issues", status=status).json() == []
    assert acli.calls == []


def test_an_id_with_shell_characters_is_refused_before_the_tracker(client, acli):
    assert post(client, "tracker-get-issue", ticket_id="1; rm -rf").status_code == 400
    assert acli.calls == []


def test_the_writes_answer_the_read_only_result_and_call_nothing(client, acli):
    comment = post(client, "tracker-comment", ticket_id="STX-1", body="hi", marker="m")
    status = post(client, "tracker-set-status", ticket_id="STX-1", status="running")

    for reply in (comment, status):
        assert reply.status_code == 200
        body = reply.json()
        assert body["read_only"] is True and body["applied"] is False
        assert "read-only" in body["message"]
    assert acli.calls == []


def test_a_write_to_a_ticket_out_of_play_is_the_same_skip(client, acli):
    assert post(client, "tracker-set-status", ticket_id="STX-2", status="done").json()["read_only"]
    assert acli.calls == []


def test_an_unknown_status_is_still_a_non_retryable_400(client):
    reply = post(client, "tracker-set-status", ticket_id="STX-1", status="nonsense")

    assert reply.status_code == 400 and reply.json()["error"]["retryable"] is False


@pytest.mark.parametrize("ticket_id", ["99999999", "stx-1", "STX-0"])
def test_an_id_that_is_not_a_jira_key_is_an_unknown_ticket_and_never_reaches_acli(
    client, acli, ticket_id
):
    reply = post(client, "tracker-get-issue", ticket_id=ticket_id)

    assert reply.status_code == 404
    assert reply.json()["error"]["retryable"] is False
    assert acli.calls == []


@pytest.mark.parametrize(
    ("kind", "status", "retryable"),
    [
        ("not_found", 404, False),
        ("auth", 401, False),
        ("rate_limit", 429, True),
        ("timeout", 504, True),
        ("unavailable", 502, True),
    ],
)
def test_acli_failures_map_to_the_error_contract(client, acli, kind, status, retryable):
    acli.error = AcliError(kind, "some message")

    reply = post(client, "tracker-get-issue", ticket_id="STX-1")

    error = reply.json()["error"]
    assert reply.status_code == status and error["retryable"] is retryable
    if kind == "rate_limit":
        assert error["retry_after_s"] > 0


def test_output_that_is_not_json_is_a_502(client, acli):
    acli.run = lambda *argv: "Work item STX-1\n"  # type: ignore[method-assign]

    assert post(client, "tracker-get-issue", ticket_id="STX-1").status_code == 502


def test_every_route_needs_the_integration_key(tracker):
    anonymous = TestClient(create_app(tracker, None, key=KEY["X-Integration-Key"]))

    assert anonymous.post("/tracker-list-issues", json={}).status_code == 403
    assert (
        anonymous.post("/tracker-comment", json={"ticket_id": "STX-1", "body": "x"}).status_code
        == 403
    )


def test_the_acceptance_criteria_come_from_the_configured_field_or_the_description():
    stub = StubAcli(
        {
            "STX-5": issue("STX-5", ["aiatm-sandbox"], customfield_10100=["one", "two"]),
            "STX-6": issue(
                "STX-6",
                ["aiatm-sandbox"],
                description={
                    "type": "doc",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "Intro"}]},
                        {
                            "type": "heading",
                            "attrs": {"level": 3},
                            "content": [{"type": "text", "text": "Acceptance criteria"}],
                        },
                        {
                            "type": "bulletList",
                            "content": [
                                {
                                    "type": "listItem",
                                    "content": [adf("It works").get("content")[0]],
                                },
                                {
                                    "type": "listItem",
                                    "content": [adf("It is tested").get("content")[0]],
                                },
                            ],
                        },
                    ],
                },
            ),
        }
    )
    field = JiraTracker(stub, scope(acceptance_field="customfield_10100"))  # type: ignore[arg-type]
    description = JiraTracker(stub, scope())  # type: ignore[arg-type]

    assert field.get_issue("STX-5")["acceptance_criteria"] == ["one", "two"]
    assert description.get_issue("STX-6")["acceptance_criteria"] == ["It works", "It is tested"]


def test_the_acceptance_field_is_asked_for_when_it_is_configured(tracker, acli):
    tracker.get_issue("STX-1")

    assert acli.calls[0][-1].endswith(",customfield_10100")


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("project = STX", '(project = STX) AND labels = "x" ORDER BY key ASC'),
        (
            "project = STX ORDER BY created DESC",
            '(project = STX) AND labels = "x" ORDER BY created DESC',
        ),
        ("project = STX order by rank", '(project = STX) AND labels = "x" order by rank'),
    ],
)
def test_scoped_jql(base, expected):
    assert scoped_jql(base, ("x",)) == expected


@pytest.mark.parametrize(
    "kwargs",
    [
        {"base_jql": ""},
        {"base_jql": "  "},
        {"labels": ('a" OR 1=1 --',)},
        {"labels": ()},
    ],
)
def test_a_tracker_without_a_scope_or_with_an_unsafe_label_does_not_start(kwargs):
    with pytest.raises(ValueError):
        JiraTracker(StubAcli(), scope(**kwargs))  # type: ignore[arg-type]


def test_adf_to_markdown_covers_the_blocks_a_ticket_uses():
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "heading",
                "attrs": {"level": 2},
                "content": [{"type": "text", "text": "Why"}],
            },
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "a"},
                    {"type": "hardBreak"},
                    {"type": "text", "text": "b"},
                ],
            },
            {
                "type": "orderedList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "first"}]}
                        ],
                    }
                ],
            },
            {"type": "codeBlock", "content": [{"type": "text", "text": "x = 1"}]},
        ],
    }

    assert adf_to_markdown(doc) == "## Why\n\na\nb\n\n1. first\n\n```\nx = 1\n```"
    assert adf_to_markdown("plain") == "plain" and adf_to_markdown(None) == ""


def test_criteria_from_text_stops_at_the_end_of_the_list():
    text = "Intro\n\nAcceptance criteria:\n- one\n- two\n\nNotes follow"

    assert criteria_from_text(text) == ["one", "two"]
    assert criteria_from_text("nothing here") == []

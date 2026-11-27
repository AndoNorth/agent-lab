import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from local_backend import util
from local_backend.app import create_app
from local_backend.tracker import FileTracker

from .conftest import KEY


def leftovers(ticket_file: Path) -> list[str]:
    """Temporary files an interrupted write would leave beside the ticket file."""
    return [p.name for p in ticket_file.parent.iterdir() if p.name.startswith(".")]


def post(client, name, **body):
    return client.post(f"/{name}", json=body)


def test_get_issue_returns_the_neutral_ticket(client):
    ticket = post(client, "tracker-get-issue", ticket_id="HOOK-102").json()

    assert ticket["id"] == ticket["key"] == "HOOK-102"
    assert ticket["title"] == "Sign webhook payloads with HMAC-SHA256"
    assert ticket["url"] is None and ticket["status"] == "ready" and ticket["project"] == "HOOK"
    assert (
        len(ticket["acceptance_criteria"]) == 3
        and "sim:small" in ticket["labels"]
        and ticket["body"]
    )


def test_an_unknown_ticket_is_a_non_retryable_404(client):
    reply = post(client, "tracker-get-issue", ticket_id="NOPE-1")

    assert reply.status_code == 404
    assert reply.json()["error"] == {
        "status": 404,
        "retryable": False,
        "message": "no ticket NOPE-1",
    }


def test_list_issues_gives_summaries_of_the_ready_items_up_to_the_limit(client):
    rows = post(client, "tracker-list-issues", status="ready", limit=3).json()

    assert [r["id"] for r in rows] == ["HOOK-102", "BILL-203", "AUTH-303"]
    assert all("body" not in r and "acceptance_criteria" not in r and r["title"] for r in rows)
    assert len(post(client, "tracker-list-issues").json()) == 6
    assert post(client, "tracker-list-issues", status="done").json() == []


def test_set_status_converges_and_persists_in_the_file(client, ticket_file):
    for status in ("running", "running", "in-review"):
        assert post(client, "tracker-set-status", ticket_id="HOOK-102", status=status).json() == {
            "status": status
        }

    assert post(client, "tracker-get-issue", ticket_id="HOOK-102").json()["status"] == "in-review"
    assert "in-review" in ticket_file.read_text()
    assert "HOOK-102" not in [r["id"] for r in post(client, "tracker-list-issues").json()]


def test_an_unknown_status_is_a_non_retryable_400(client):
    reply = post(client, "tracker-set-status", ticket_id="HOOK-102", status="nonsense")

    assert reply.status_code == 400 and reply.json()["error"]["retryable"] is False


def test_a_marker_updates_the_comment_in_place_and_never_duplicates(client, ticket_file):
    first = post(
        client, "tracker-comment", ticket_id="HOOK-102", body="first-body", marker="m1"
    ).json()["comment_id"]
    other = post(client, "tracker-comment", ticket_id="HOOK-102", body="plain").json()["comment_id"]
    again = post(
        client, "tracker-comment", ticket_id="HOOK-102", body="second-body", marker="m1"
    ).json()["comment_id"]

    assert again == first and other != first
    text = ticket_file.read_text()
    assert text.count("second-body") == 1 and "first-body" not in text and "plain" in text


def test_a_hand_edit_is_picked_up_by_the_next_request(client, ticket_file):
    assert len(post(client, "tracker-list-issues").json()) == 6
    text = ticket_file.read_text()
    if ticket_file.suffix == ".json":
        data = json.loads(text)
        data["tickets"].append({"id": "NEW-1", "title": "Added by hand", "status": "ready"})
        ticket_file.write_text(json.dumps(data))
    else:
        ticket_file.write_text(
            text + "\n  - id: NEW-1\n    title: Added by hand\n    status: ready\n"
        )

    rows = post(client, "tracker-list-issues").json()

    assert len(rows) == 7 and rows[-1]["id"] == "NEW-1" and rows[-1]["key"] == "NEW-1"


def test_a_yaml_rewrite_keeps_the_comments_of_the_file(tmp_path):
    path = tmp_path / "todo.yml"
    path.write_text(
        "# my todo list\ntickets:\n  # the first one\n  - id: a\n    title: A\n    status: ready  # go\n"
    )
    tracker = FileTracker(path)

    tracker.set_status("a", "running")
    tracker.comment("a", "hello", None)

    text = path.read_text()
    assert "# my todo list" in text and "# the first one" in text and "# go" in text
    assert "status: running" in text and "hello" in text


@pytest.mark.parametrize(
    ("edit", "named"),
    [
        (lambda t: t["tickets"][1].update(id="HOOK-102"), "item 2 (HOOK-102) repeats an id"),
        (
            lambda t: t["tickets"][2].update(status="blocked"),
            "item 3 (AUTH-303) has the unknown status 'blocked'",
        ),
        (lambda t: t["tickets"][3].pop("id"), "item 4 has a missing or invalid id"),
        (lambda t: t["tickets"][0].update(title=""), "item 1 (HOOK-102) has no title"),
    ],
)
def test_an_invalid_item_fails_every_operation_with_a_non_retryable_error_naming_it(
    client, ticket_file, edit, named
):
    from ruamel.yaml import YAML

    yaml = YAML()
    data = (
        json.loads(ticket_file.read_text())
        if ticket_file.suffix == ".json"
        else yaml.load(ticket_file.read_text())
    )
    edit(data)
    with ticket_file.open("w") as out:
        json.dump(data, out) if ticket_file.suffix == ".json" else yaml.dump(data, out)

    for name, body in (
        ("tracker-list-issues", {}),
        ("tracker-get-issue", {"ticket_id": "BILL-203"}),
        ("tracker-set-status", {"ticket_id": "BILL-203", "status": "running"}),
    ):
        reply = client.post(f"/{name}", json=body)
        assert reply.status_code == 422 and reply.json()["error"]["retryable"] is False
        assert named in reply.json()["error"]["message"]


def test_a_file_that_does_not_parse_or_is_missing_is_a_422(client, ticket_file):
    ticket_file.write_text("tickets: [unclosed" if ticket_file.suffix == ".yaml" else "{not json")
    assert post(client, "tracker-list-issues").status_code == 422
    ticket_file.unlink()
    assert "cannot read" in post(client, "tracker-list-issues").json()["error"]["message"]


def test_a_write_is_atomic_and_leaves_no_temporary_file(client, ticket_file, monkeypatch):
    post(client, "tracker-set-status", ticket_id="HOOK-102", status="running")
    assert not leftovers(ticket_file)

    before = ticket_file.read_text()
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        TestClient(client.app, raise_server_exceptions=True).post(
            "/tracker-set-status", headers=KEY, json={"ticket_id": "HOOK-102", "status": "done"}
        )

    assert ticket_file.read_text() == before
    assert not leftovers(ticket_file)


def test_a_rewrite_keeps_the_mode_of_the_file(client, ticket_file):
    ticket_file.chmod(0o664)
    post(client, "tracker-set-status", ticket_id="HOOK-102", status="running")

    assert ticket_file.stat().st_mode & 0o777 == 0o664


@pytest.mark.parametrize("headers", [{}, {"X-Integration-Key": ""}, {"X-Integration-Key": "wrong"}])
def test_a_missing_empty_or_wrong_key_is_a_403(ticket_file, headers):
    client = TestClient(create_app(FileTracker(ticket_file), key="test-key"))

    reply = client.post("/tracker-list-issues", json={}, headers=headers)

    assert reply.status_code == 403 and reply.json()["error"]["retryable"] is False


def test_a_service_with_no_key_configured_rejects_everything(ticket_file):
    client = TestClient(create_app(FileTracker(ticket_file), key=""))

    assert (
        client.post("/tracker-list-issues", json={}, headers={"X-Integration-Key": ""}).status_code
        == 403
    )


def test_a_group_whose_backend_is_not_selected_has_no_routes(ticket_file):
    client = TestClient(
        create_app(FileTracker(ticket_file), None, key="k"), headers={"X-Integration-Key": "k"}
    )

    assert client.post("/codehost-get-digest", json={}).status_code == 404
    assert client.get("/healthz").json() == {"status": "ok", "tracker": True, "codehost": False}


def test_a_bad_input_is_a_non_retryable_400(client):
    assert post(client, "tracker-get-issue", ticket_id="../etc").status_code == 400
    assert client.post("/tracker-comment", json={"ticket_id": "HOOK-102"}).status_code == 400


def test_upsert_comment_ids_do_not_collide_after_a_hand_deletion():
    comments = [{"id": "c1", "body": "a"}, {"id": "c3", "body": "b"}]

    assert util.upsert_comment(comments, "c", None) == "c4"


def test_a_yaml_rewrite_changes_only_the_edited_line_of_the_sample(tmp_path):
    sample = (
        Path(__file__).resolve().parents[3] / "seeds" / "file-tracker" / "tickets.yaml"
    ).read_text()
    path = tmp_path / "tickets.yaml"
    path.write_text(sample)

    FileTracker(path).set_status("HOOK-102", "running")

    changed = [
        (a, b)
        for a, b in zip(sample.splitlines(), path.read_text().splitlines(), strict=True)
        if a != b
    ]
    assert changed == [("    status: ready", "    status: running")]


def test_the_file_tracker_offers_no_views_has_no_cache_and_reads_fresh(client):
    assert client.post("/tracker-views").json() == {
        "groups": [], "sprints": [], "default_group": None, "default_sprint": None,
    }  # fmt: skip
    assert client.post("/tracker-cache-evict", json={}).json() == {"evicted": 0}
    listed = client.post("/tracker-list-issues", json={}).json()
    assert listed and all(
        t["cached"] is False and t["stale"] is False and t["read_at"] for t in listed
    )


def test_the_file_tracker_refuses_a_group_or_a_sprint(client):
    for body in ({"group": "x"}, {"sprint": "backlog"}):
        assert client.post("/tracker-list-issues", json=body).status_code == 400

import json

import pytest
from fastapi.testclient import TestClient

from jira_tracker import scope as scope_file
from jira_tracker.acli import AcliError
from jira_tracker.cache import ReadCache
from jira_tracker.tracker import JiraTracker
from local_backend.app import create_app
from local_backend.util import PortError

from .conftest import BASE_JQL, KEY, StubAcli, issue, scope

TEAMS = {
    "backend": 'cf[10001] = "aaa"',
    "infra": 'cf[10001] = "bbb"',
}
STATUS_MAP = {"To Do": "ready", "In Progress": "running", "Done": "done"}


def team_issue(key, team, status, labels=("aiatm-sandbox",)):
    return issue(
        key,
        list(labels),
        status={"name": status},
        customfield_10001={"id": "x", "name": team},
    )


def tracker_for(acli, **kw):
    return JiraTracker(acli, scope(team_field="customfield_10001", **kw))  # type: ignore[arg-type]


def test_the_listing_is_scoped_by_every_group_the_sprint_and_the_dispatch_status():
    acli = StubAcli({})
    tracker = tracker_for(
        acli,
        groups=TEAMS,
        sprints={"active": "sprint in openSprints()"},
        sprint="active",
        status_map=STATUS_MAP,
    )

    tracker.list_issues("ready", 20)

    # One search per team, because a listing cannot return the team field.
    jqls = [c[c.index("--jql") + 1] for c in acli.calls]
    assert jqls == [
        f'({BASE_JQL}) AND labels = "aiatm-sandbox" AND (cf[10001] = "{team}")'
        ' AND (sprint in openSprints()) AND status in ("To Do") ORDER BY key ASC'
        for team in ("aaa", "bbb")
    ]


def test_a_listing_asks_acli_search_only_for_fields_it_accepts():
    acli = StubAcli({})
    tracker_for(acli, groups=TEAMS).list_issues("ready", 5)

    for call in acli.calls:
        fields = call[call.index("--fields") + 1].split(",")
        assert "project" not in fields and not any(f.startswith("customfield_") for f in fields)


def test_a_listed_ticket_takes_its_team_from_the_group_that_matched():
    acli = StubAcli({})
    acli.search_output = [issue("STX-1", ["aiatm-sandbox"], status={"name": "To Do"})]
    (ticket,) = tracker_for(acli, groups=TEAMS).list_issues("ready", 5)

    assert ticket["team"] == next(iter(TEAMS))


def test_one_chosen_group_narrows_the_listing_to_that_team():
    acli = StubAcli({})
    tracker_for(acli, groups=TEAMS, group="infra").list_issues("ready", 5)

    jql = acli.calls[0][acli.calls[0].index("--jql") + 1]
    assert 'cf[10001] = "bbb"' in jql and 'cf[10001] = "aaa"' not in jql


def test_several_opt_in_labels_are_any_of():
    acli = StubAcli({})
    tracker_for(acli, labels=("aiatm-sandbox", "claude-ticket")).list_issues("ready", 5)

    jql = acli.calls[0][acli.calls[0].index("--jql") + 1]
    assert 'labels in ("aiatm-sandbox", "claude-ticket")' in jql


def test_a_ticket_carries_its_team_its_jira_status_and_the_neutral_status():
    acli = StubAcli({"STX-1": team_issue("STX-1", "Syntrix - Backend", "To Do")})
    ticket = tracker_for(acli, status_map=STATUS_MAP).get_issue("STX-1")

    assert (ticket["team"], ticket["tracker_status"], ticket["status"]) == (
        "Syntrix - Backend",
        "To Do",
        "ready",
    )


def test_a_status_that_is_not_mapped_reads_as_no_status_but_is_still_shown():
    acli = StubAcli({"STX-1": team_issue("STX-1", "T", "Rejected")})
    ticket = tracker_for(acli, status_map=STATUS_MAP).get_issue("STX-1")

    assert ticket["status"] is None and ticket["tracker_status"] == "Rejected"


def test_listing_by_a_neutral_status_asks_for_the_jira_statuses_that_map_to_it():
    acli = StubAcli({})
    tracker = tracker_for(acli, status_map={**STATUS_MAP, "Blocked": "running"})

    assert tracker.list_issues("failed", 10) == []
    assert acli.calls == []
    tracker.list_issues("running", 10)
    assert 'status in ("In Progress", "Blocked")' in acli.calls[0][acli.calls[0].index("--jql") + 1]


def test_a_status_write_names_the_jira_status_a_person_should_move_the_ticket_to():
    tracker = tracker_for(StubAcli({}), status_map=STATUS_MAP)

    assert tracker.set_status("STX-1", "running")["wanted"] == "In Progress"
    assert "wanted" not in tracker.set_status("STX-1", "in-review")
    assert tracker.set_status("STX-1", "done")["read_only"] is True


def test_a_second_listing_inside_the_ttl_does_not_ask_jira_again():
    acli = StubAcli({"STX-1": team_issue("STX-1", "T", "To Do")})
    tracker = JiraTracker(acli, scope(cache_ttl_s=60))  # type: ignore[arg-type]

    tracker.list_issues("ready", 5)
    tracker.list_issues("ready", 5)

    assert len(acli.calls) == 1


def test_an_expired_entry_is_served_when_jira_cannot_be_reached_and_not_when_it_refuses():
    acli = StubAcli({"STX-1": team_issue("STX-1", "T", "To Do")})
    tracker = JiraTracker(acli, scope(cache_ttl_s=0.01))  # type: ignore[arg-type]
    tracker.list_issues("ready", 5)
    tracker._cache._entries = {k: {**v, "at": 0} for k, v in tracker._cache._entries.items()}

    acli.error = AcliError("unavailable", "JIRA is down")
    assert [t["id"] for t in tracker.list_issues("ready", 5)] == ["STX-1"]
    acli.error = AcliError("auth", "not logged in")
    with pytest.raises(Exception, match="not logged in"):
        tracker.list_issues("ready", 5)


def test_the_cache_survives_a_restart_through_its_file(tmp_path):
    path = tmp_path / "cache.json"
    first = ReadCache(60, path)
    first.put(("a", "b"), "out")

    assert ReadCache(60, path).fresh(("a", "b")) == "out"


def test_a_replay_serves_only_what_was_cached_and_never_calls_acli(tmp_path):
    path = tmp_path / "cache.json"
    key = ReadCache.key(
        (
            "jira", "workitem", "search", "--jql",
            f'({BASE_JQL}) AND status in ("To Do") ORDER BY key ASC', "--json", "--limit", "5", "--fields",
            "key,summary,description,labels,issuetype,priority,status",
        )
    )  # fmt: skip
    path.write_text(
        json.dumps({key: {"at": 0, "out": json.dumps([team_issue("STX-9", "T", "To Do")])}})
    )
    replay = JiraTracker(None, scope(labels=(), replay=True, demo_no_label=True, cache_file=path))

    assert [t["id"] for t in replay.list_issues("ready", 5)] == ["STX-9"]
    with pytest.raises(PortError) as err:
        replay.get_issue("STX-2")
    assert err.value.status == 404


def test_only_the_demo_setting_waives_the_opt_in_label(monkeypatch):
    monkeypatch.delenv("AIATM_PROFILE", raising=False)
    with pytest.raises(ValueError, match="opt-in label"):
        scope(labels=()).validate()
    with pytest.raises(ValueError, match="opt-in label"):
        scope(labels=(), replay=True).validate()
    scope(labels=(), demo_no_label=True).validate()


def test_the_demo_setting_is_refused_in_the_live_profile(monkeypatch):
    monkeypatch.setenv("AIATM_PROFILE", "live")

    with pytest.raises(ValueError, match="live profile"):
        scope(labels=(), demo_no_label=True).validate()
    with pytest.raises(ValueError, match="live profile"):
        scope_file.load(
            {
                "AIATM_JIRA_BASE_JQL": "project = STX",
                "AIATM_JIRA_DEMO_NO_LABEL": "1",
                "AIATM_JIRA_SANDBOX_LABEL": "",
            }
        ).validate()


def test_the_dispatch_statuses_default_to_to_do_and_done_or_rejected_never_list():
    acli = StubAcli({})
    tracker = tracker_for(acli, status_map={**STATUS_MAP, "Rejected": "failed"})

    tracker.list_issues("ready", 5)
    tracker.list_issues("failed", 5)

    ready, failed = acli.calls
    assert 'status in ("To Do")' in ready[ready.index("--jql") + 1]
    assert "Done" not in ready[ready.index("--jql") + 1]
    assert 'status in ("Rejected")' in failed[failed.index("--jql") + 1]


def test_a_scope_can_name_other_dispatch_statuses():
    acli = StubAcli({})
    tracker_for(acli, dispatch_statuses=("To Do", "Ready for Dev")).list_issues("ready", 5)

    assert 'status in ("To Do", "Ready for Dev")' in acli.calls[0][acli.calls[0].index("--jql") + 1]


def test_a_scope_file_is_read_and_checked(tmp_path):
    path = tmp_path / "scope.yaml"
    path.write_text(
        """
base_jql: project = STX
opt_in_labels: [aiatm-sandbox, claude-ticket]
fields: {team: customfield_10001}
status_map: {"To Do": ready}
groups: {backend: 'cf[10001] = "aaa"'}
sprints: {active: 'sprint in openSprints()'}
default_sprint: active
"""
    )
    loaded = scope_file.load({"AIATM_JIRA_CONFIG_FILE": str(path), "AIATM_JIRA_GROUP": "backend"})

    assert loaded.labels == ("aiatm-sandbox", "claude-ticket")
    assert (loaded.group, loaded.sprint, loaded.team_field) == (
        "backend",
        "active",
        "customfield_10001",
    )
    with pytest.raises(ValueError, match="not defined"):
        scope_file.load({"AIATM_JIRA_CONFIG_FILE": str(path), "AIATM_JIRA_GROUP": "nope"})


@pytest.mark.parametrize(
    "bad", [{"status_map": {"To Do": "started"}}, {"team_field": "team"}, {"groups": {"a b": "x"}}]
)
def test_a_bad_scope_does_not_start(bad):
    with pytest.raises(ValueError):
        scope(**bad).validate()


def test_the_service_lists_the_teams_over_http():
    acli = StubAcli({"STX-1": team_issue("STX-1", "Syntrix - Backend", "To Do")})
    app = create_app(tracker_for(acli, status_map=STATUS_MAP), None, key="test-key")

    rows = (
        TestClient(app, headers=KEY)
        .post("/tracker-list-issues", json={"status": "ready", "limit": 5})
        .json()
    )

    assert rows[0]["team"] == "Syntrix - Backend" and rows[0]["tracker_status"] == "To Do"


def test_a_list_limit_in_the_scope_widens_a_listing_the_caller_sized_small():
    acli = StubAcli({})
    tracker = tracker_for(acli, list_limit=200)

    tracker.list_issues("ready", 50)

    (call,) = acli.calls
    assert call[call.index("--limit") + 1] == "200"


def test_a_list_limit_out_of_range_does_not_start():
    with pytest.raises(ValueError, match="list_limit"):
        scope(list_limit=501).validate()

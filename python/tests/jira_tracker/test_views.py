"""The view selection, the refresh and the cache cleanup of the tracker port, over the JIRA tracker."""

import pytest
from fastapi.testclient import TestClient

from jira_tracker.acli import AcliError
from jira_tracker.cache import ReadCache
from jira_tracker.tracker import JiraTracker
from local_backend.app import create_app
from local_backend.util import PortError

from .conftest import StubAcli, issue, scope

TEAMS = {"backend": 'cf[10001] = "aaa"', "infra": 'cf[10001] = "bbb"'}
SPRINTS = {"active": "sprint in openSprints()", "backlog": "sprint is EMPTY"}


def tracker(acli, **kw):
    kw.setdefault("groups", TEAMS)
    kw.setdefault("sprints", SPRINTS)
    kw.setdefault("sprint", "active")
    cache = ReadCache(kw.pop("ttl", 0.0))
    return JiraTracker(acli, scope(**kw), cache), cache


def jqls(acli):
    return [c[c.index("--jql") + 1] for c in acli.calls if "search" in c]


def test_views_offer_only_the_names_of_the_scope_file():
    t, _ = tracker(StubAcli({}))

    assert t.views() == {
        "groups": ["backend", "infra"],
        "sprints": ["active", "backlog"],
        "default_group": None,
        "default_sprint": "active",
    }


def test_a_chosen_group_and_sprint_replace_the_default_view():
    acli = StubAcli({})
    tracker(acli)[0].list_issues("ready", 5, group="infra", sprint="backlog")

    (jql,) = jqls(acli)
    assert 'cf[10001] = "bbb"' in jql and "sprint is EMPTY" in jql and "openSprints" not in jql


def test_a_name_that_was_not_offered_is_refused_and_never_reaches_acli():
    acli = StubAcli({})
    t, _ = tracker(acli)

    for kw in ({"group": 'x" OR project = OTHER'}, {"sprint": "all"}):
        with pytest.raises(PortError) as err:
            t.list_issues("ready", 5, **kw)
        assert err.value.status == 400
    assert acli.calls == []


def test_a_list_carries_when_it_was_read_and_whether_the_cache_served_it():
    acli = StubAcli({})
    acli.search_output = [issue("STX-1", ["aiatm-sandbox"], status={"name": "To Do"})]
    t, _ = tracker(acli, ttl=300)

    first = t.list_issues("ready", 5)[0]
    second = t.list_issues("ready", 5)[0]

    assert first["cached"] is False and second["cached"] is True
    assert second["read_at"] == first["read_at"]


def test_refresh_reads_past_the_cache_once_and_keeps_the_new_answer():
    acli = StubAcli({})
    t, _ = tracker(acli, ttl=300, groups={"backend": TEAMS["backend"]})

    t.list_issues("ready", 5)
    t.list_issues("ready", 5)
    assert len(jqls(acli)) == 1
    t.list_issues("ready", 5, refresh=True)
    assert len(jqls(acli)) == 2
    assert t.list_issues("ready", 5) == [] and len(jqls(acli)) == 2


def test_evicting_a_ticket_drops_its_own_read_and_the_lists_that_hold_it():
    acli = StubAcli(
        {"STX-1": issue("STX-1", ["aiatm-sandbox"]), "STX-2": issue("STX-2", ["aiatm-sandbox"])}
    )
    acli.search_output = [issue("STX-1", ["aiatm-sandbox"]), issue("STX-2", ["aiatm-sandbox"])]
    t, cache = tracker(acli, ttl=300, groups={"backend": TEAMS["backend"]})
    t.list_issues("ready", 5)
    t.get_issue("STX-1")
    t.get_issue("STX-2")

    assert t.evict("STX-1") == {"evicted": 2}
    t.get_issue("STX-2")
    assert sum("view" in c for c in acli.calls) == 2


def test_evicting_without_a_ticket_clears_the_cache_and_a_bad_key_is_refused():
    acli = StubAcli({})
    t, cache = tracker(acli, ttl=300)
    t.list_issues("ready", 5)

    assert t.evict()["evicted"] >= 1
    assert cache.fresh(("anything",)) is None
    with pytest.raises(PortError):
        t.evict("not a key")


def test_the_http_routes_pass_the_choice_and_the_eviction_through():
    acli = StubAcli({})
    t, _ = tracker(acli)
    client = TestClient(create_app(t, None, "k"))
    h = {"X-Integration-Key": "k"}

    assert client.post("/tracker-views", headers=h).json()["groups"] == ["backend", "infra"]
    ok = client.post("/tracker-list-issues", headers=h, json={"group": "infra", "refresh": True})
    bad = client.post("/tracker-list-issues", headers=h, json={"group": "nope"})
    assert ok.status_code == 200 and bad.status_code == 400
    assert client.post("/tracker-cache-evict", headers=h, json={}).json() == {"evicted": 0}


def test_a_list_served_from_the_cache_because_the_tracker_is_down_is_marked_stale():
    acli = StubAcli({})
    acli.search_output = [issue("STX-1", ["aiatm-sandbox"], status={"name": "To Do"})]
    t, _ = tracker(acli, ttl=300, groups={"backend": TEAMS["backend"]})
    first = t.list_issues("ready", 5)[0]
    assert first["stale"] is False

    acli.error = AcliError("unavailable", "JIRA is down")
    (down,) = t.list_issues("ready", 5, refresh=True)

    assert down["stale"] is True and down["cached"] is True and down["read_at"] == first["read_at"]


def test_a_plain_cache_hit_is_cached_but_not_stale():
    acli = StubAcli({})
    acli.search_output = [issue("STX-1", ["aiatm-sandbox"], status={"name": "To Do"})]
    t, _ = tracker(acli, ttl=300)
    t.list_issues("ready", 5)

    hit = t.list_issues("ready", 5)[0]

    assert hit["cached"] is True and hit["stale"] is False


def test_evict_with_no_ticket_drops_every_cached_read():
    acli = StubAcli({})
    acli.search_output = [issue("STX-1", ["aiatm-sandbox"], status={"name": "To Do"})]
    t, _ = tracker(acli, ttl=300)
    t.list_issues("ready", 5)
    t.list_issues("ready", 5, group="infra")

    assert t.evict()["evicted"] == 2

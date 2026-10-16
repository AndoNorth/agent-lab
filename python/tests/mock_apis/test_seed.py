from mock_apis.seed import SEED_TICKETS


def test_sixteen_tickets_four_per_project():
    projects = [t["key"].split("-")[0] for t in SEED_TICKETS]

    assert len(SEED_TICKETS) == 16
    assert {p: projects.count(p) for p in set(projects)} == {
        "HOOK": 4,
        "BILL": 4,
        "AUTH": 4,
        "BUG": 4,
    }


def test_keys_are_unique_and_profiles_are_known():
    keys = [t["key"] for t in SEED_TICKETS]

    assert len(set(keys)) == 16
    assert {t["sim"] for t in SEED_TICKETS} <= {"small", "medium", "large", "ambiguous", "flaky-mr"}


def test_the_vague_bug_is_ambiguous():
    bug = next(t for t in SEED_TICKETS if t["key"] == "BUG-404")

    assert bug["sim"] == "ambiguous"
    assert bug["acceptance"] == []


def test_one_ticket_carries_the_flaky_merge_request_scenario():
    flaky = [t["key"] for t in SEED_TICKETS if t["sim"] == "flaky-mr"]

    assert flaky == ["BILL-204"]

import pytest

import targets
from ticket_agent.service import InvalidRequest, RunService


class NoClient:
    pass


def service(registry=None):
    return RunService(NoClient(), "q", check_worker=False, registry=registry or targets.load())


def test_no_target_keeps_the_stack_default_repo():
    assert service()._resolve_target(None, None) is None


def test_target_resolves_to_plain_values_from_the_registry():
    resolved = service()._resolve_target("syntrix-code", "ui/app")

    assert resolved == {
        "id": "syntrix-code",
        "project": "cs-global/research-and-development/software/portfolio/cloud/syntrix/syntrix-code",
        "workdir": "ui/app",
    }


def test_workdir_alone_applies_to_the_default_target():
    assert service()._resolve_target(None, "docs") == {
        "id": "sandbox",
        "project": "",
        "workdir": "docs",
    }


@pytest.mark.parametrize(
    "target,workdir", [("nope", None), ("syntrix-code", "../x"), ("syntrix-code", "/etc")]
)
def test_unknown_target_or_bad_workdir_is_an_invalid_request(target, workdir):
    with pytest.raises(InvalidRequest):
        service()._resolve_target(target, workdir)


def test_a_read_only_target_cannot_start_a_run():
    with pytest.raises(InvalidRequest, match="read only"):
        service()._resolve_target("syntrix-deploy", None)


def test_targets_listing_has_no_project_or_mirror():
    listing = service().targets()

    assert listing["default"] == "sandbox"
    assert {t["id"] for t in listing["targets"]} >= {"sandbox", "syntrix-code", "syntrix-deploy"}
    assert all(set(t) == {"id", "name", "kind", "workdirs", "write"} for t in listing["targets"])

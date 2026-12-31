import pytest

import targets
from ticket_agent.service import InvalidRequest, RunService

# A deployment's real targets come from its own file, so the tests name placeholder repos and load them from text.
REGISTRY = targets.parse(
    """
default: sandbox
targets:
  - {id: sandbox, name: Sandbox repo, kind: sandbox, base: main, workdirs: ["."], write: true}
  - id: example-code
    name: Example code
    kind: real
    project: group/example-code
    mirror: example-code
    base: main
    workdirs: [".", "src", "docs"]
    read_repos: [example-deploy]
    write: true
  - {id: example-deploy, name: Example deploy, kind: real, project: group/example-deploy, base: main, write: false}
"""
)


class NoClient:
    pass


def service(registry=None):
    return RunService(NoClient(), "q", check_worker=False, registry=registry or REGISTRY)


def test_no_target_keeps_the_stack_default_repo():
    assert service()._resolve_target(None, None) is None


def test_target_resolves_to_plain_values_from_the_registry():
    resolved = service()._resolve_target("example-code", "src/app")

    assert resolved == {
        "id": "example-code",
        "project": "group/example-code",
        "workdir": "src/app",
    }


def test_workdir_alone_applies_to_the_default_target():
    assert service()._resolve_target(None, "docs") == {
        "id": "sandbox",
        "project": "",
        "workdir": "docs",
    }


@pytest.mark.parametrize(
    "target,workdir", [("nope", None), ("example-code", "../x"), ("example-code", "/etc")]
)
def test_unknown_target_or_bad_workdir_is_an_invalid_request(target, workdir):
    with pytest.raises(InvalidRequest):
        service()._resolve_target(target, workdir)


def test_a_read_only_target_cannot_start_a_run():
    with pytest.raises(InvalidRequest, match="read only"):
        service()._resolve_target("example-deploy", None)


def test_targets_listing_has_no_project_or_mirror():
    listing = service().targets()

    assert listing["default"] == "sandbox"
    assert {t["id"] for t in listing["targets"]} == {"sandbox", "example-code", "example-deploy"}
    assert all(set(t) == {"id", "name", "kind", "workdirs", "write"} for t in listing["targets"])


# Intent: GitHub issue #176, the wrapper hands a target's mr block to the workflow as plain values.
def test_a_target_with_an_mr_block_carries_it_into_the_resolved_target():
    reg = targets.parse(
        "targets: [{id: a, project: g/p, mr: {title: '{type}: {title}', default_type: fix, label_types: {Bug: fix}}}]"
    )

    resolved = service(reg)._resolve_target("a", None)

    assert resolved["mr"]["title"] == "{type}: {title}"
    assert resolved["mr"]["label_types"] == (("bug", "fix"),)


def test_a_target_without_an_mr_block_resolves_without_one():
    assert "mr" not in service()._resolve_target("example-code", None)

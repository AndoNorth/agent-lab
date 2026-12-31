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


# Intent: GitHub issue #176 and the captain's answer on the review: a run that names no target takes the default target's mr block.
MR_REGISTRY = targets.parse(
    """
default: a
targets:
  - {id: a, project: g/p, mr: {title: '{type}: {title}', default_type: fix, label_types: {Bug: fix}}}
  - {id: b, project: g/q}
"""
)


def test_a_target_with_an_mr_block_gives_it_as_plain_values():
    mr = service(MR_REGISTRY)._mr_format("a")

    assert mr["title"] == "{type}: {title}"
    assert mr["label_types"] == (("bug", "fix"),)


def test_a_run_that_names_no_target_takes_the_default_targets_mr_block():
    assert service(MR_REGISTRY)._mr_format(None) == service(MR_REGISTRY)._mr_format("a")
    assert service(MR_REGISTRY)._resolve_target(None, None) is None


def test_a_target_without_an_mr_block_gives_none():
    assert service(MR_REGISTRY)._mr_format("b") is None
    assert service()._mr_format(None) is None


async def test_start_puts_the_default_targets_mr_block_in_the_run_input_when_no_target_is_named():
    from types import SimpleNamespace

    started = []

    class Client:
        async def list_workflows(self, *args, **kwargs):
            return
            yield

        async def count_workflows(self, *args, **kwargs):
            return SimpleNamespace(count=0)

        async def start_workflow(self, workflow, run_input, **kwargs):
            started.append(run_input)

    await RunService(Client(), "q", check_worker=False, registry=MR_REGISTRY).start(
        "HOOK-1", "200k"
    )

    assert started[0].target is None
    assert started[0].mr_format["title"] == "{type}: {title}"

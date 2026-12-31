from pathlib import Path

import pytest

import pipelines
from ticket_agent.service import InvalidRequest, RunService

TEMPLATE = Path(__file__).resolve().parents[3] / "workspace-template" / "pipelines"
TWO = """
id: backend
steps:
  - type: fetch_ticket
  - type: plan
  - type: approve_plan
  - type: implement
  - type: validate
    commands: [make test]
  - type: open_mr
"""


class NoClient:
    pass


def service(registry):
    return RunService(NoClient(), "q", check_worker=False, pipelines=registry)


def test_without_a_pipelines_registry_a_run_uses_the_built_in_flow():
    assert service(None)._resolve_pipeline(None) is None


def test_the_default_pipeline_resolves_to_plain_values():
    resolved = service(pipelines.load_dir(TEMPLATE))._resolve_pipeline(None)

    assert resolved["id"] == "default"
    assert [s["type"] for s in resolved["steps"]][:3] == ["fetch_ticket", "plan", "approve_plan"]
    assert resolved["steps"][1] == {
        "type": "plan",
        "agent": "worker",
        "may_ask": True,
        "commands": [],
        "on_fail": "fail",
    }


def test_an_unknown_pipeline_is_an_invalid_request():
    with pytest.raises(InvalidRequest, match="unknown pipeline"):
        service(pipelines.load_dir(TEMPLATE))._resolve_pipeline("nope")


def test_naming_a_pipeline_with_no_registry_is_an_invalid_request():
    with pytest.raises(InvalidRequest, match="no pipelines"):
        service(None)._resolve_pipeline("default")


def test_a_pipeline_the_workflow_cannot_run_yet_is_refused(tmp_path):
    (tmp_path / "default.yaml").write_text(Path(TEMPLATE / "default.yaml").read_text())
    (tmp_path / "backend.yaml").write_text(TWO)
    reg = pipelines.load_dir(tmp_path)

    with pytest.raises(InvalidRequest, match="not runnable"):
        service(reg)._resolve_pipeline("backend")


def test_a_pipeline_with_a_prepare_step_is_runnable_and_sets_the_flag(tmp_path):
    default = Path(TEMPLATE / "default.yaml").read_text()
    (tmp_path / "default.yaml").write_text(default)
    (tmp_path / "shaped.yaml").write_text(
        default.replace("id: default", "id: shaped").replace(
            "  - type: fetch_ticket\n", "  - type: fetch_ticket\n  - type: prepare\n", 1
        )
    )
    reg = pipelines.load_dir(tmp_path)

    resolved = service(reg)._resolve_pipeline("shaped")

    assert [s["type"] for s in resolved["steps"]][:2] == ["fetch_ticket", "prepare"]
    assert not any(s["type"] == "prepare" for s in service(reg)._resolve_pipeline(None)["steps"])


def test_a_pipeline_with_an_investigation_and_its_gate_is_runnable(tmp_path):
    default = Path(TEMPLATE / "default.yaml").read_text()
    (tmp_path / "default.yaml").write_text(default)
    (tmp_path / "shaped.yaml").write_text(
        default.replace("id: default", "id: shaped").replace(
            "  - type: fetch_ticket\n",
            "  - type: fetch_ticket\n  - type: investigate\n  - type: approve_investigation\n",
            1,
        )
    )
    reg = pipelines.load_dir(tmp_path)

    resolved = service(reg)._resolve_pipeline("shaped")

    assert [s["type"] for s in resolved["steps"]][:3] == [
        "fetch_ticket",
        "investigate",
        "approve_investigation",
    ]


def test_the_targets_listing_offers_the_runnable_pipelines_and_the_default():
    listing = service(pipelines.load_dir(TEMPLATE)).targets()

    ids = [p["id"] for p in listing["pipelines"]]
    assert listing["default_pipeline"] == "default"
    assert "default" in ids
    assert all(
        set(p) == {"id", "name", "shapes", "spec_template", "destination"}
        for p in listing["pipelines"]
    )
    shaped = next(p for p in listing["pipelines"] if p["id"] == "shaped")
    assert (shaped["shapes"], shaped["spec_template"]) == (True, "decision-cards")
    assert next(p for p in listing["pipelines"] if p["id"] == "default")["shapes"] is False


def test_the_targets_listing_has_no_pipelines_when_none_are_configured():
    listing = service(None).targets()

    assert listing["pipelines"] == []
    assert listing["default_pipeline"] is None


def test_a_run_without_a_named_pipeline_uses_its_targets_default():
    import targets as targets_mod

    registry = targets_mod.parse(
        "default: a\ntargets:\n  - {id: a, name: A, kind: sandbox, pipeline: shaped}\n  - {id: b, name: B, kind: sandbox}\n"
    )
    svc = RunService(
        NoClient(),
        "q",
        check_worker=False,
        pipelines=pipelines.load_dir(TEMPLATE),
        registry=registry,
    )

    assert svc._target_pipeline("a") == "shaped"
    assert svc._target_pipeline(None) == "shaped"
    assert svc._target_pipeline("b") is None
    assert svc._target_pipeline("nope") is None
    assert svc._resolve_pipeline(svc._target_pipeline("a"))["id"] == "shaped"


# Interactive speccing, piece 4: the Start choices of template and auto mode.
def shaped_pipeline():
    return service(pipelines.load_dir(TEMPLATE))._resolve_pipeline("shaped")


def test_a_start_choice_of_template_overrides_the_pipelines_own_default():
    chosen = RunService._apply_spec_choices(shaped_pipeline(), "superpowers", False)

    assert shaped_pipeline()["spec_template"] == "decision-cards"
    assert chosen["spec_template"] == "superpowers"


def test_no_start_choice_leaves_the_pipeline_as_it_is():
    plain = service(pipelines.load_dir(TEMPLATE))._resolve_pipeline("default")

    assert RunService._apply_spec_choices(plain, None, False) is plain


@pytest.mark.parametrize("template,auto", [("superpowers", False), (None, True)])
def test_a_template_or_auto_mode_on_a_pipeline_that_does_not_shape_is_refused(template, auto):
    plain = service(pipelines.load_dir(TEMPLATE))._resolve_pipeline("default")

    with pytest.raises(InvalidRequest, match="shape step"):
        RunService._apply_spec_choices(plain, template, auto)


def test_an_unknown_template_is_an_invalid_request():
    with pytest.raises(InvalidRequest, match="invalid spec_template"):
        RunService._apply_spec_choices(shaped_pipeline(), "wiki", False)


def test_the_targets_listing_offers_both_templates_with_decision_cards_first():
    listing = service(pipelines.load_dir(TEMPLATE)).targets()

    assert listing["spec_templates"] == [
        {"id": "decision-cards", "name": "Decision cards"},
        {"id": "superpowers", "name": "Superpowers spec"},
    ]


# Interactive speccing, story 9: a run on a ticket starts from the spec a spec-only run saved there.
class _Found:
    def __init__(self, run_id):
        self.id = run_id


class _ListsRuns:
    def __init__(self, ids):
        self.ids = ids
        self.queries = []

    async def list_workflows(self, query, limit=None):
        self.queries.append(query)
        for run_id in self.ids:
            yield _Found(run_id)


async def test_a_later_run_starts_from_the_newest_completed_run_that_saved_a_spec(monkeypatch):
    from ticket_agent.budget import new_budget
    from ticket_agent.models import RunState, RunView

    # HOOK-10's run shares the HOOK-1 prefix and is never read; the newest run saved nothing, the next one did.
    client = _ListsRuns(
        [
            "run-HOOK-10-aaaaaaaa",
            "run-HOOK-1-11111111",
            "run-HOOK-1-22222222",
            "run-HOOK-1-33333333",
        ]
    )
    views = {
        "run-HOOK-1-11111111": RunView(
            "run-HOOK-1-11111111", RunState.COMPLETED, new_budget("200k"), result={"mr_url": "u"}
        ),
        "run-HOOK-1-22222222": RunView(
            "run-HOOK-1-22222222",
            RunState.COMPLETED,
            new_budget("200k"),
            result={"spec_saved": {"spec_md_version": 1, "comment_id": "c"}},
        ),
    }

    svc = RunService(client, "q", check_worker=False)

    async def get(run_id):
        return views.get(run_id)

    monkeypatch.setattr(svc, "_safe_get", get)

    assert await svc._saved_spec_run("HOOK-1") == "run-HOOK-1-22222222"
    assert 'ExecutionStatus="Completed"' in client.queries[0]

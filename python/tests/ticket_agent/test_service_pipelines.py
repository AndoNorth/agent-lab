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
    assert all(set(p) == {"id", "name"} for p in listing["pipelines"])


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

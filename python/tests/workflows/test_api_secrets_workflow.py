import json
from pathlib import Path

WORKFLOW = Path(__file__).parents[3] / "workflows" / "api-secrets.json"


def test_secrets_workflow_keeps_no_execution_data():
    wf = json.loads(WORKFLOW.read_text())
    settings = wf["settings"]
    assert settings["saveDataSuccessExecution"] == "none"
    assert settings["saveDataErrorExecution"] == "none"
    assert settings["saveManualExecutions"] is False
    assert "pinData" not in wf
    assert not any("pinData" in node or "pinned" in node for node in wf["nodes"])


def test_start_workflow_keeps_no_execution_data_and_forwards_the_client():
    wf = json.loads((WORKFLOW.parent / "api-runs-start.json").read_text())
    assert wf["settings"]["saveDataSuccessExecution"] == "none"
    assert wf["settings"]["saveDataErrorExecution"] == "none"
    assert wf["settings"]["saveManualExecutions"] is False
    for name, file in (("Start run", "api-runs-start.json"), ("Store secret", "api-secrets.json")):
        flow = json.loads((WORKFLOW.parent / file).read_text())
        node = next(n for n in flow["nodes"] if n["name"] == name)
        names = [p["name"] for p in node["parameters"]["headerParameters"]["parameters"]]
        assert names == ["X-Client-Id"]

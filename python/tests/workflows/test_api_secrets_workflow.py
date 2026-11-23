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

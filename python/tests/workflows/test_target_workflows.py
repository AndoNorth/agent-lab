import json
import shutil
import subprocess
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).parents[3] / "workflows"


def load(name: str) -> dict:
    return json.loads((WORKFLOWS / name).read_text())


def node(wf: dict, name: str) -> dict:
    return next(n for n in wf["nodes"] if n["name"] == name)


def test_start_forwards_the_target_and_workdir_to_the_wrapper():
    body = node(load("api-runs-start.json"), "Start run")["parameters"]["jsonBody"]
    assert "target: $json.body.target" in body
    assert "workdir: $json.body.workdir" in body


def test_targets_route_lists_the_wrapper_registry():
    wf = load("api-targets.json")
    assert node(wf, "Webhook")["parameters"]["path"] == "targets"
    assert node(wf, "Webhook")["parameters"]["httpMethod"] == "GET"
    assert node(wf, "List targets")["parameters"]["url"].endswith("/targets")


def test_artifact_route_reads_the_run_artifacts_through_the_wrapper():
    wf = load("api-run-artifact.json")
    url = node(wf, "Get artifact")["parameters"]["url"]
    assert node(wf, "Webhook")["parameters"]["path"] == "run-artifact"
    assert node(wf, "Webhook")["parameters"]["httpMethod"] == "GET"
    assert "/artifacts" in url and "query.name" in url and "query.version" in url
    assert node(wf, "Get artifact")["credentials"]["httpHeaderAuth"]["name"] == "Integration Key"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the n8n code node")
def test_gitlab_request_only_reaches_allowed_projects():
    wf = load("lib-gitlab-request.json")
    code = next(n for n in wf["nodes"] if "allowed" in n["parameters"].get("jsCode", ""))[
        "parameters"
    ]["jsCode"]
    script = """
const run = (env, json) => { try { return new Function('$env', '$input', CODE)(env, { first: () => ({ json }) })[0].json.url; } catch (e) { return 'ERR ' + e.message; } };
const reqs = [{ method: 'GET', path: '/x' }];
const env = { GITLAB_PROJECT: 'a/b', GITLAB_PROJECTS: 'c/d, e/f' };
console.log(JSON.stringify([
  run(env, { ctx: { input: {} }, reqs }),
  run(env, { ctx: { input: { project: 'e/f' } }, reqs }),
  run(env, { ctx: { input: { project: 'evil/x' } }, reqs }),
]));
""".replace("CODE", json.dumps(code))
    out = json.loads(
        subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    )
    assert out[0].endswith("/projects/a%2Fb/x")
    assert out[1].endswith("/projects/e%2Ff/x")
    assert out[2].startswith("ERR") and "allow list" in out[2]

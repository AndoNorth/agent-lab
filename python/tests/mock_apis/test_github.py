import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mock_apis.app import create_app

REPO = "/github/repos/acme/sandbox"
AUTH = {"Authorization": "Bearer ghp_dummydummy", "X-GitHub-Api-Version": "2022-11-28"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "mock.db")))


def get(client, path, **params):
    return client.get(REPO + path, params=params, headers=AUTH)


def names(issue) -> list[str]:
    return [label["name"] for label in issue["labels"]]


def test_sixteen_issues_numbered_in_seed_order_with_the_agent_labels(client):
    issues = get(client, "/issues", labels="agent:ready", per_page=100).json()

    assert [i["number"] for i in issues] == list(range(1, 17))
    hook = issues[1]
    assert hook["title"].startswith("HOOK-102: Sign webhook payloads")
    assert {"agent:ready", "project:HOOK", "type:Story", "priority:Medium", "sim:small"} <= set(
        names(hook)
    )
    assert "## Acceptance criteria\n- Header is the hex HMAC-SHA256 of the raw body" in hook["body"]
    assert hook["state"] == "open" and hook["html_url"].endswith("/issues/2")


def test_the_vague_ticket_has_no_acceptance_section(client):
    bug = get(client, "/issues/16").json()

    assert bug["title"].startswith("BUG-404")
    assert "Acceptance criteria" not in bug["body"]


def test_requests_without_a_token_or_api_version_are_rejected(client):
    assert client.get(REPO + "/issues").status_code == 401
    assert (
        client.get(REPO + "/issues", headers={"Authorization": "Bearer ghp_dummydummy"}).status_code
        == 400
    )


def test_listing_filters_by_label_state_and_page(client):
    client.post(f"{REPO}/issues/3/labels", json={"labels": ["agent:running"]}, headers=AUTH)
    client.delete(f"{REPO}/issues/3/labels/agent:ready", headers=AUTH)

    ready = get(client, "/issues", labels="agent:ready", per_page=100).json()
    page2 = get(client, "/issues", per_page=5, page=2).json()

    assert 3 not in [i["number"] for i in ready] and len(ready) == 15
    assert [i["number"] for i in page2] == [6, 7, 8, 9, 10]
    assert get(client, "/issues", state="closed").json() == []


def test_labels_are_added_removed_and_a_missing_one_is_a_404(client):
    added = client.post(f"{REPO}/issues/2/labels", json={"labels": ["agent:running"]}, headers=AUTH)
    again = client.post(f"{REPO}/issues/2/labels", json={"labels": ["agent:running"]}, headers=AUTH)
    removed = client.delete(f"{REPO}/issues/2/labels/agent:ready", headers=AUTH)
    missing = client.delete(f"{REPO}/issues/2/labels/agent:ready", headers=AUTH)

    assert "agent:running" in [label["name"] for label in added.json()]
    assert len([label for label in again.json() if label["name"] == "agent:running"]) == 1
    assert removed.status_code == 200 and "agent:ready" not in [
        label["name"] for label in removed.json()
    ]
    assert missing.status_code == 404


def test_creating_a_label_twice_is_a_422_already_exists(client):
    first = client.post(
        f"{REPO}/labels", json={"name": "agent:failed", "color": "d73a4a"}, headers=AUTH
    )
    again = client.post(
        f"{REPO}/labels", json={"name": "agent:failed", "color": "d73a4a"}, headers=AUTH
    )

    assert first.status_code == 201
    assert again.status_code == 422 and again.json()["errors"][0]["code"] == "already_exists"


def test_comments_are_created_listed_since_updated_and_deleted(client):
    created = client.post(f"{REPO}/issues/2/comments", json={"body": "hello"}, headers=AUTH)
    comment_id = created.json()["id"]

    listed = get(client, "/issues/2/comments", per_page=100).json()
    future = get(client, "/issues/2/comments", since="2999-01-01T00:00:00Z").json()
    patched = client.patch(
        f"{REPO}/issues/comments/{comment_id}", json={"body": "edited"}, headers=AUTH
    ).json()
    gone = client.delete(f"{REPO}/issues/comments/{comment_id}", headers=AUTH)

    assert created.status_code == 201
    assert [c["body"] for c in listed] == ["hello"]
    assert future == []
    assert patched["body"] == "edited"
    assert gone.status_code == 204 and get(client, "/issues/2/comments").json() == []


def test_a_pull_request_shares_numbering_and_shows_up_in_the_issue_list_with_a_pull_request_key(
    client,
):
    created = client.post(
        f"{REPO}/pulls",
        json={"title": "t", "head": "agent/2-aaaaaaaa", "base": "main", "body": "b"},
        headers=AUTH,
    )

    pull = created.json()
    listed = get(client, "/issues", per_page=100).json()
    as_issue = get(client, f"/issues/{pull['number']}").json()

    assert created.status_code == 201 and pull["number"] == 17
    assert (
        pull["head"]["ref"] == "agent/2-aaaaaaaa"
        and pull["base"]["ref"] == "main"
        and pull["state"] == "open"
    )
    assert pull["merged"] is False and len(pull["head"]["sha"]) == 40
    assert "pull_request" in listed[-1] and "pull_request" in as_issue
    assert "pull_request" not in listed[0]


def test_pull_requests_are_found_by_head_and_a_duplicate_create_is_a_422(client):
    body = {"title": "t", "head": "agent/2-aaaaaaaa", "base": "main", "body": "b"}
    client.post(f"{REPO}/pulls", json=body, headers=AUTH)

    again = client.post(f"{REPO}/pulls", json=body, headers=AUTH)
    found = get(client, "/pulls", head="acme:agent/2-aaaaaaaa", state="open").json()
    other = get(client, "/pulls", head="acme:agent/9-bbbbbbbb", state="open").json()

    assert again.status_code == 422 and "already exists" in json.dumps(again.json())
    assert [p["number"] for p in found] == [17] and other == []
    assert get(client, "/pulls/17").json()["number"] == 17
    assert get(client, "/pulls/2").status_code == 404


def test_the_flaky_mr_ticket_fails_the_first_pull_request_call_for_each_branch_only(client):
    # Issue 8 is BILL-204, the one seeded with sim:flaky-mr.
    def create(head):
        return client.post(
            f"{REPO}/pulls",
            json={"title": "t", "head": head, "base": "main", "body": "b"},
            headers=AUTH,
        )

    first = create("agent/8-aaaaaaaa")
    retry = create("agent/8-aaaaaaaa")
    other_branch = create("agent/8-bbbbbbbb")
    ordinary = create("agent/2-aaaaaaaa")

    assert first.status_code == 500 and first.json() == {"message": "Server Error"}
    assert retry.status_code == 201
    assert other_branch.status_code == 500
    assert ordinary.status_code == 201
    assert [p["head"]["ref"] for p in get(client, "/pulls").json()] == [
        "agent/8-aaaaaaaa",
        "agent/2-aaaaaaaa",
    ]


def test_comments_on_a_pull_request_are_issue_comments(client):
    pull = client.post(
        f"{REPO}/pulls", json={"title": "t", "head": "b", "base": "main"}, headers=AUTH
    ).json()

    posted = client.post(
        f"{REPO}/issues/{pull['number']}/comments", json={"body": "note"}, headers=AUTH
    )

    assert posted.status_code == 201
    assert get(client, f"/issues/{pull['number']}/comments").json()[0]["body"] == "note"


def test_the_tree_contents_and_readme_come_from_the_sandbox_package(client):
    tree = get(client, "/git/trees/main", recursive="1").json()
    contents = get(client, "/contents/src/acme/billing.py", ref="main").json()
    readme = get(client, "/readme").json()

    paths = [entry["path"] for entry in tree["tree"]]
    assert (
        "src/acme/billing.py" in paths
        and "README.md" in paths
        and all(entry["type"] == "blob" for entry in tree["tree"])
    )
    assert contents["encoding"] == "base64" and contents["type"] == "file"
    import base64

    assert "class Invoice" in base64.b64decode(contents["content"]).decode()
    assert "acme-app" in base64.b64decode(readme["content"]).decode()
    assert get(client, "/contents/nope.py").status_code == 404
    assert get(client, "/contents/../../etc/passwd").status_code == 404


def test_an_unknown_issue_is_a_404(client):
    assert get(client, "/issues/999").status_code == 404
    assert (
        client.post(f"{REPO}/issues/999/comments", json={"body": "x"}, headers=AUTH).status_code
        == 404
    )


@pytest.mark.parametrize(
    ("mode", "status"), [("429", 429), ("403_rate_limit", 403), ("500", 500), ("503", 503)]
)
def test_a_failure_rule_fails_the_next_calls_to_its_target_only(client, mode, status):
    client.post("/_admin/failures", json={"target": "tracker", "mode": mode, "count": 2})

    first = get(client, "/issues/2")
    second = get(client, "/issues/2")
    third = get(client, "/issues/2")

    assert [first.status_code, second.status_code, third.status_code] == [status, status, 200]
    assert get(client, "/pulls").status_code == 200


def test_the_rate_limit_modes_look_like_githubs(client):
    client.post("/_admin/failures", json={"target": "tracker", "mode": "429", "count": 1})
    client.post(
        "/_admin/failures", json={"target": "codehost", "mode": "403_rate_limit", "count": 1}
    )

    primary = get(client, "/issues/2")
    secondary = get(client, "/pulls")

    assert primary.headers["retry-after"] == "2" and "rate limit" in primary.json()["message"]
    # The secondary limit carries a message and no retry-after, which the n8n mapping must still catch.
    assert (
        "retry-after" not in secondary.headers
        and "secondary rate limit" in secondary.json()["message"]
    )


def test_a_rule_until_cleared_keeps_failing_and_clear_stops_it(client):
    client.post(
        "/_admin/failures", json={"target": "tracker", "mode": "503", "until_cleared": True}
    )

    assert [get(client, "/issues/2").status_code for _ in range(3)] == [503, 503, 503]
    client.post("/_admin/failures", json={"clear": True})

    assert get(client, "/issues/2").status_code == 200


def test_comments_on_a_pull_request_fail_as_the_code_host(client):
    pull = client.post(
        f"{REPO}/pulls", json={"title": "t", "head": "b", "base": "main"}, headers=AUTH
    ).json()
    client.post("/_admin/failures", json={"target": "codehost", "mode": "500", "count": 1})

    assert get(client, "/issues/2/comments").status_code == 200
    assert get(client, f"/issues/{pull['number']}/comments").status_code == 500


def test_timeout_mode_holds_the_connection_then_answers_504(client):
    client.app.state.chaos.timeout_hold_s = 0.05
    client.post("/_admin/failures", json={"target": "tracker", "mode": "timeout", "count": 1})

    assert get(client, "/issues/2").status_code == 504


def test_a_bad_rule_is_a_400(client):
    assert (
        client.post("/_admin/failures", json={"target": "tracker", "mode": "melt"}).status_code
        == 400
    )
    assert (
        client.post("/_admin/failures", json={"target": "nowhere", "mode": "500"}).status_code
        == 400
    )


def test_latency_is_per_target_and_resets(client):
    assert (
        client.post("/_admin/latency", json={"target": "tracker", "ms": 5}).json()["latency_ms"][
            "tracker"
        ]
        == 5
    )
    assert client.post("/_admin/latency", json={"target": "tracker", "ms": -1}).status_code == 400

    assert client.post("/_admin/latency", json={"reset": True}).json()["latency_ms"] == {
        "llm": 0,
        "tracker": 0,
        "codehost": 0,
    }


def test_failures_hit_the_llm_with_an_anthropic_shaped_error(client):
    client.post("/_admin/failures", json={"target": "llm", "mode": "429", "count": 1})

    response = client.post(
        "/llm/v1/messages", json={"messages": [{"role": "user", "content": "x"}]}
    )

    assert response.status_code == 429 and response.json()["error"]["type"] == "rate_limit_error"
    assert response.headers["retry-after"] == "2"


def test_reset_restores_the_seed_data_and_clears_rules(client):
    client.post(f"{REPO}/issues/2/labels", json={"labels": ["agent:running"]}, headers=AUTH)
    client.post(f"{REPO}/pulls", json={"title": "t", "head": "b", "base": "main"}, headers=AUTH)
    client.post(
        "/_admin/failures", json={"target": "tracker", "mode": "500", "until_cleared": True}
    )

    reset = client.post("/_admin/reset").json()

    assert reset["issues"] == 16
    assert get(client, "/issues/2").status_code == 200
    assert "agent:running" not in names(get(client, "/issues/2").json())
    assert get(client, "/pulls").json() == []
    assert client.get("/_admin/config").json()["failures"] == []


def test_the_repository_reports_its_default_branch(client):
    assert get(client, "").json()["default_branch"] == "main"


def test_labels_are_listed_in_pages_and_the_repo_reports_issues_enabled(client):
    first = get(client, "/labels", per_page=3).json()
    everything = get(client, "/labels", per_page=100).json()

    assert len(first) == 3 and len(everything) > 3
    assert {"agent:ready", "project:HOOK"} <= {label["name"] for label in everything}
    assert get(client, "").json()["has_issues"] is True


def open_pull(client, head="agent/2-aaaaaaaa"):
    body = {"head": head, "base": "main", "title": "HOOK-102"}
    return client.post(REPO + "/pulls", json=body, headers=AUTH).json()


def test_check_runs_follow_the_branch_then_the_default_until_reset(client):
    pull = open_pull(client)
    sha = pull["head"]["sha"]
    assert get(client, f"/commits/{sha}/check-runs").json() == {"total_count": 0, "check_runs": []}

    run = {"name": "build", "status": "completed", "conclusion": "failure"}
    client.post("/_admin/github/check-runs", json={"runs": [run]})
    listed = get(client, f"/commits/{sha}/check-runs").json()
    assert [(r["name"], r["conclusion"]) for r in listed["check_runs"]] == [("build", "failure")]

    ok = {"name": "build", "status": "completed", "conclusion": "success"}
    client.post("/_admin/github/check-runs", json={"branch": pull["head"]["ref"], "runs": [ok]})
    assert (
        get(client, f"/commits/{sha}/check-runs").json()["check_runs"][0]["conclusion"] == "success"
    )

    client.post("/_admin/reset")
    pull = open_pull(client)
    assert get(client, f"/commits/{pull['head']['sha']}/check-runs").json()["total_count"] == 0


def test_forbidden_check_runs_answer_403_as_a_fine_grained_token_gets_until_reset(client):
    sha = open_pull(client)["head"]["sha"]
    client.post("/_admin/github/check-runs", json={"forbidden": True})
    refused = get(client, f"/commits/{sha}/check-runs")
    assert (refused.status_code, refused.json()["message"]) == (
        403,
        "Resource not accessible by personal access token",
    )

    client.post("/_admin/reset")
    sha = open_pull(client)["head"]["sha"]
    assert get(client, f"/commits/{sha}/check-runs").status_code == 200


def test_check_runs_of_an_unknown_commit_are_not_found_and_bad_runs_are_refused(client):
    assert get(client, "/commits/deadbeef/check-runs").status_code == 404
    bad = client.post("/_admin/github/check-runs", json={"runs": [{"name": "x", "status": "done"}]})
    assert bad.status_code == 400


def test_a_check_runs_summary_is_served_as_its_output(client):
    pull = open_pull(client)
    run = {"name": "lint", "status": "completed", "conclusion": "failure", "summary": "E501"}
    client.post("/_admin/github/check-runs", json={"runs": [run]})
    served = get(client, f"/commits/{pull['head']['sha']}/check-runs").json()["check_runs"][0]
    assert served["output"] == {"title": "lint", "summary": "E501"}


def test_check_runs_are_listed_newest_first_as_github_lists_them(client):
    """GitHub lists a commit's check runs newest first, and the get-mr workflow keeps the highest id of a name."""
    pull = open_pull(client)
    newer = {"name": "PR title", "status": "completed", "conclusion": "success"}
    older = {"name": "PR title", "status": "completed", "conclusion": "failure"}
    client.post("/_admin/github/check-runs", json={"runs": [newer, older]})
    listed = get(client, f"/commits/{pull['head']['sha']}/check-runs").json()["check_runs"]

    assert [r["conclusion"] for r in listed] == ["success", "failure"]
    assert listed[0]["id"] > listed[1]["id"]


def test_actions_runs_and_their_jobs_are_listed_for_the_head_commit(client):
    pull = open_pull(client)
    sha = pull["head"]["sha"]
    assert get(client, "/actions/runs", head_sha=sha).json() == {
        "total_count": 0,
        "workflow_runs": [],
    }

    job = {
        "name": "build",
        "status": "completed",
        "conclusion": "failure",
        "steps": [{"name": "Run tests", "conclusion": "failure"}],
    }
    run = {"name": "CI", "status": "completed", "conclusion": "failure", "jobs": [job]}
    client.post("/_admin/github/actions-runs", json={"runs": [run]})
    listed = get(client, "/actions/runs", head_sha=sha).json()["workflow_runs"]
    assert [(r["name"], r["conclusion"], r["head_sha"]) for r in listed] == [("CI", "failure", sha)]
    jobs = get(client, f"/actions/runs/{listed[0]['id']}/jobs").json()["jobs"]
    assert [(j["name"], j["conclusion"], j["steps"][0]["name"]) for j in jobs] == [
        ("build", "failure", "Run tests")
    ]

    assert get(client, "/actions/runs/1/jobs").status_code == 404
    other = client.post("/_admin/github/actions-runs", json={"branch": "other", "runs": [run]})
    assert other.json() == {"runs": 1}
    ids = {r["id"] for r in get(client, "/actions/runs", head_sha=sha).json()["workflow_runs"]}
    assert listed[0]["id"] in ids


def test_forbidden_actions_reads_answer_403_until_reset_and_bad_runs_are_refused(client):
    sha = open_pull(client)["head"]["sha"]
    client.post("/_admin/github/actions-runs", json={"forbidden": True})
    assert get(client, "/actions/runs", head_sha=sha).status_code == 403
    assert get(client, "/actions/runs/7000/jobs").status_code == 403

    client.post("/_admin/reset")
    assert get(client, "/actions/runs", head_sha=sha).status_code == 200
    bad = client.post(
        "/_admin/github/actions-runs", json={"runs": [{"name": "CI", "status": "done"}]}
    )
    assert bad.status_code == 400


GITHUB_WORKFLOWS = Path(__file__).parents[3] / "workflows" / "backends" / "github"
CRITERIA_SCRIPT = "const criteria = (text) => {BODY}; console.log(JSON.stringify(criteria(JSON.parse(process.argv[1]))));"


def criteria_through(workflow: str, text: str) -> list[str]:
    wf = json.loads((GITHUB_WORKFLOWS / workflow).read_text())
    code = next(
        n["parameters"]["jsCode"]
        for n in wf["nodes"]
        if "const criteria" in n["parameters"].get("jsCode", "")
    )
    fn = re.search(r"const criteria = \(text\) => (\{.*?\n\});\n", code, re.S).group(1)
    script = CRITERIA_SCRIPT.replace("{BODY}", fn)
    out = subprocess.run(
        ["node", "-e", script, json.dumps(text)], capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout)


def with_body(client, number: int, body: str) -> str:
    return client.patch(f"{REPO}/issues/{number}", json={"body": body}, headers=AUTH).json()["body"]


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node runs the n8n code node")


@needs_node
@pytest.mark.parametrize("workflow", ["int-tracker-get-issue.json", "int-tracker-list-issues.json"])
@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("## Acceptance", ["first", "second"]),
        ("## Acceptance criteria", ["first", "second"]),
        ("### acceptance:", ["first", "second"]),
        ("## Acceptance tests", []),
        (None, []),
    ],
)
def test_criteria_read_under_a_tolerant_heading(client, workflow, heading, expected):
    text = "Why.\n\n" + (f"{heading}\n- first\n- second\n" if heading else "- stray\n")

    assert criteria_through(workflow, with_body(client, 3, text)) == expected


@needs_node
def test_the_vague_ticket_yields_no_criteria(client):
    body = get(client, "/issues/16").json()["body"]

    assert criteria_through("int-tracker-get-issue.json", body) == []


def test_seeded_issues_are_the_owners_and_an_admin_made_issue_is_a_strangers(client):
    seeded = get(client, "/issues/1").json()
    made = client.post(
        "/_admin/github/issue", json={"title": "Do my bidding", "login": "mallory"}
    ).json()
    listed = get(client, "/issues", labels="agent:ready", per_page=100).json()

    assert (seeded["author_association"], seeded["user"]["login"]) == ("OWNER", "mock-user")
    assert (made["author_association"], made["user"]["login"]) == ("NONE", "mallory")
    assert [i["author_association"] for i in listed][-1] == "NONE" and len(listed) == 17


def test_a_deleted_admin_issue_leaves_the_seed_and_a_bad_association_is_a_400(client):
    made = client.post("/_admin/github/issue", json={"title": "x"}).json()
    client.delete(f"/_admin/github/issue/{made['number']}")
    bad = client.post("/_admin/github/issue", json={"title": "x", "author_association": "KING"})

    assert len(get(client, "/issues", per_page=100).json()) == 16
    assert bad.status_code == 400

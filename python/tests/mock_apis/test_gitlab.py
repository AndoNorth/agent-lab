import pytest
from fastapi.testclient import TestClient

from mock_apis.app import create_app
from mock_apis.github import SANDBOX_ROOT

API = "/gitlab/api/v4/projects/mock%2Fsandbox"
AUTH = {"PRIVATE-TOKEN": "glpat-dummydummy"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "mock.db")))


def get(client, path, **params):
    return client.get(API + path, params=params, headers=AUTH)


def open_mr(client, branch="agent/2-aaaaaaaa", **extra):
    body = {"source_branch": branch, "target_branch": "main", "title": "HOOK-102", **extra}
    return client.post(f"{API}/merge_requests", json=body, headers=AUTH)


def test_a_request_without_a_token_or_for_another_project_is_refused(client):
    assert client.get(f"{API}/merge_requests").status_code == 401
    other = client.get("/gitlab/api/v4/projects/mock%2Fother/merge_requests", headers=AUTH)
    assert other.status_code == 404


def test_a_merge_request_has_gitlabs_fields_and_no_pipeline_in_the_list(client):
    made = open_mr(client, description="the body")

    assert made.status_code == 201
    mr = made.json()
    assert mr["iid"] == 1 and mr["state"] == "opened"
    assert mr["source_branch"] == "agent/2-aaaaaaaa" and mr["target_branch"] == "main"
    assert mr["web_url"].endswith("/mock/sandbox/-/merge_requests/1")
    assert len(mr["sha"]) == 40 and mr["head_pipeline"] is None
    listed = get(client, "/merge_requests", source_branch="agent/2-aaaaaaaa", state="opened").json()
    assert [m["iid"] for m in listed] == [1] and "head_pipeline" not in listed[0]
    assert get(client, "/merge_requests/1").json()["head_pipeline"] is None


def test_a_second_open_merge_request_for_a_branch_is_a_409_naming_the_first(client):
    open_mr(client)

    again = open_mr(client)

    assert again.status_code == 409
    assert "already exists" in again.json()["message"][0] and "!1" in again.json()["message"][0]


def test_a_merge_request_needs_a_branch_a_target_and_a_title(client):
    for missing in ("source_branch", "target_branch", "title"):
        body = {"source_branch": "b", "target_branch": "main", "title": "t"} | {missing: ""}
        done = client.post(f"{API}/merge_requests", json=body, headers=AUTH)
        assert done.status_code == 400 and missing in done.json()["error"]


def test_the_admin_sets_the_pipeline_and_the_state_of_a_branch(client):
    open_mr(client)

    done = client.post(
        "/_admin/gitlab/merge-request",
        json={"branch": "agent/2-aaaaaaaa", "pipeline": "failed", "state": "merged"},
    )

    assert done.json() == {"merge_requests": [1]}
    mr = get(client, "/merge_requests/1").json()
    assert mr["head_pipeline"]["status"] == "failed" and mr["state"] == "merged"
    assert mr["merged_at"] is not None
    bad = client.post("/_admin/gitlab/merge-request", json={"branch": "x", "pipeline": "green"})
    assert bad.status_code == 400
    assert client.post("/_admin/gitlab/merge-request", json={"branch": "x"}).status_code == 404


def test_notes_are_created_updated_listed_and_deleted_on_their_merge_request(client):
    open_mr(client)
    note = client.post(f"{API}/merge_requests/1/notes", json={"body": "one"}, headers=AUTH).json()

    updated = client.put(
        f"{API}/merge_requests/1/notes/{note['id']}", json={"body": "two"}, headers=AUTH
    ).json()
    listed = get(client, "/merge_requests/1/notes", sort="asc").json()

    assert updated["id"] == note["id"] and [n["body"] for n in listed] == ["two"]
    assert listed[0]["system"] is False and listed[0]["noteable_iid"] == 1
    assert (
        client.delete(f"{API}/merge_requests/1/notes/{note['id']}", headers=AUTH).status_code == 204
    )
    assert get(client, "/merge_requests/1/notes").json() == []
    unknown = client.post(f"{API}/merge_requests/9/notes", json={"body": "x"}, headers=AUTH)
    assert unknown.status_code == 404


def test_the_tree_lists_the_sandbox_files_in_pages_and_the_raw_file_is_served(client):
    flat = get(client, "/repository/tree", recursive="true", per_page=100).json()
    blobs = [e["path"] for e in flat if e["type"] == "blob"]
    first = get(client, "/repository/tree", recursive="true", per_page=3, page=1).json()
    beyond = get(client, "/repository/tree", recursive="true", per_page=100, page=9).json()

    assert "README.md" in blobs and "src/acme/webhooks.py" in blobs
    assert any(e["type"] == "tree" and e["path"] == "src/acme" for e in flat)
    assert len(first) == 3 and beyond == []
    raw = get(client, "/repository/files/src%2Facme%2Fwebhooks.py/raw", ref="main")
    assert (
        raw.status_code == 200 and raw.text == (SANDBOX_ROOT / "src/acme/webhooks.py").read_text()
    )
    package = get(client, "/repository/files/pyproject.toml/raw", ref="main")
    assert package.status_code == 200
    assert get(client, "/repository/files/nope.py/raw", ref="main").status_code == 404
    assert get(client, "/repository/files/../etc/passwd/raw", ref="main").status_code == 404


def test_an_injected_codehost_failure_is_a_gitlab_shaped_error(client):
    client.post("/_admin/failures", json={"target": "codehost", "mode": "429", "count": 1})
    limited = get(client, "/merge_requests")
    client.post(
        "/_admin/failures", json={"target": "codehost", "mode": "403_rate_limit", "count": 1}
    )
    secondary = get(client, "/merge_requests")
    client.post("/_admin/failures", json={"target": "codehost", "mode": "500", "count": 1})
    broken = get(client, "/merge_requests")

    assert limited.status_code == 429 and limited.headers["retry-after"] == "2"
    assert secondary.status_code == 429 and secondary.headers["retry-after"] == "2"
    assert broken.status_code == 500
    assert get(client, "/merge_requests").status_code == 200


def test_the_first_merge_request_call_for_a_flaky_ticket_answers_500(client):
    # Mock issue 8 carries sim:flaky-mr, and the run's branch is agent/<issue number>-<suffix>.
    first = open_mr(client, branch="agent/8-aaaaaaaa")
    retry = open_mr(client, branch="agent/8-aaaaaaaa")

    assert first.status_code == 500 and retry.status_code == 201


def test_new_merge_requests_start_with_the_pipeline_the_admin_set_until_reset(client):
    done = client.post("/_admin/gitlab/new-merge-request-pipeline", json={"pipeline": "failed"})
    assert done.json() == {"pipeline": "failed"}

    open_mr(client)
    assert get(client, "/merge_requests/1").json()["head_pipeline"]["status"] == "failed"

    client.post("/_admin/reset")
    open_mr(client, branch="agent/3-bbbbbbbb")
    assert get(client, "/merge_requests/1").json()["head_pipeline"] is None
    bad = client.post("/_admin/gitlab/new-merge-request-pipeline", json={"pipeline": "green"})
    assert bad.status_code == 400


def test_a_pipelines_jobs_are_what_the_admin_set_for_the_branch_or_for_all_until_reset(client):
    open_mr(client)
    client.post(
        "/_admin/gitlab/merge-request", json={"branch": "agent/2-aaaaaaaa", "pipeline": "failed"}
    )
    assert get(client, "/pipelines/5001/jobs").json() == []

    jobs = [{"name": "build", "status": "failed", "failure_reason": "script_failure"}]
    assert client.post("/_admin/gitlab/pipeline-jobs", json={"jobs": jobs}).json() == {"jobs": 1}
    assert [j["name"] for j in get(client, "/pipelines/5001/jobs").json()] == ["build"]

    ok = [{"name": "build", "status": "success"}, {"name": "test", "status": "running"}]
    client.post("/_admin/gitlab/pipeline-jobs", json={"branch": "agent/2-aaaaaaaa", "jobs": ok})
    assert [j["status"] for j in get(client, "/pipelines/5001/jobs").json()] == [
        "success",
        "running",
    ]

    assert get(client, "/pipelines/5009/jobs").status_code == 404
    bad = client.post(
        "/_admin/gitlab/pipeline-jobs", json={"jobs": [{"name": "x", "status": "done"}]}
    )
    assert bad.status_code == 400
    client.post("/_admin/reset")
    open_mr(client)
    client.post(
        "/_admin/gitlab/merge-request", json={"branch": "agent/2-aaaaaaaa", "pipeline": "failed"}
    )
    assert get(client, "/pipelines/5001/jobs").json() == []

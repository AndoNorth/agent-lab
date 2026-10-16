import json
import stat

from .conftest import push_branch, sh


def post(client, name, **body):
    return client.post(f"/{name}", json=body)


def open_mr(client, branch="agent/HOOK-102-ab12cd34", **kw):
    return post(
        client,
        "codehost-open-mr",
        ticket_id="HOOK-102",
        branch=branch,
        title="HOOK-102: sign",
        body="Body",
        **kw,
    )


def test_the_digest_reads_the_base_branch(client):
    digest = post(
        client, "codehost-get-digest", hint_paths=["src/acme/webhooks.py", "missing.py"]
    ).json()

    assert digest["default_branch"] == "main"
    assert "src/acme/webhooks.py" in digest["files"] and "README.md" in digest["files"]
    assert digest["readme"].startswith("#") and len(digest["readme"]) <= 4000
    assert [s["path"] for s in digest["snippets"]] == ["src/acme/webhooks.py"] and "def " in digest[
        "snippets"
    ][0]["text"]


def test_the_digest_works_without_a_body(client):
    assert client.post("/codehost-get-digest").json()["files"]


def test_an_mr_opened_twice_is_one_record(client, git_root):
    tip = push_branch(git_root, "agent/HOOK-102-ab12cd34")

    first, second = open_mr(client).json(), open_mr(client, base="main").json()

    assert first == second
    assert first == {
        "id": "agent-HOOK-102-ab12cd34",
        "url": None,
        "branch": "agent/HOOK-102-ab12cd34",
        "base": "main",
        "title": "HOOK-102: sign",
        "state": "open",
        "head_sha": tip,
    }
    assert [p.name for p in (git_root / "mrs").iterdir()] == ["agent-HOOK-102-ab12cd34.json"]
    assert post(client, "codehost-get-mr", mr_id=first["id"]).json() == first


def test_a_merge_is_derived_from_the_repo(client, git_root):
    push_branch(git_root, "agent/HOOK-102-ab12cd34")
    mr = open_mr(client).json()

    assert mr["state"] == "open"
    repo = git_root / "repo.git"
    branch_tip = sh("rev-parse", "refs/heads/agent/HOOK-102-ab12cd34", cwd=repo).strip()
    sh("update-ref", "refs/heads/main", branch_tip, cwd=repo)

    merged = post(client, "codehost-get-mr", mr_id=mr["id"]).json()

    assert merged["state"] == "merged" and merged["head_sha"] == branch_tip


def test_a_branch_with_nothing_to_merge_is_not_reported_merged(client, git_root):
    push_branch(git_root, "agent/empty-1", commit=False)

    assert open_mr(client, "agent/empty-1").json()["state"] == "open"


def test_an_mr_for_a_branch_that_is_not_pushed_is_a_404(client):
    reply = open_mr(client, "agent/nowhere-1")

    assert reply.status_code == 404 and reply.json()["error"]["retryable"] is False


def test_an_unknown_mr_is_a_404_and_a_bad_branch_or_id_a_400(client):
    assert post(client, "codehost-get-mr", mr_id="nope").status_code == 404
    assert post(client, "codehost-get-mr", mr_id="a/b").status_code == 400
    assert open_mr(client, "agent/../main").status_code == 400
    assert open_mr(client, "-x").status_code == 400


def test_ids_that_collide_after_the_slash_replacement_are_refused(client, git_root):
    push_branch(git_root, "agent/a-b")
    push_branch(git_root, "agent-a/b")
    assert open_mr(client, "agent/a-b").status_code == 200

    assert open_mr(client, "agent-a/b").status_code == 409


def test_an_mr_comment_with_a_marker_updates_in_place(client, git_root):
    push_branch(git_root, "agent/HOOK-102-ab12cd34")
    mr_id = open_mr(client).json()["id"]

    first = post(client, "codehost-comment-mr", mr_id=mr_id, body="one", marker="m").json()[
        "comment_id"
    ]
    second = post(client, "codehost-comment-mr", mr_id=mr_id, body="two", marker="m").json()[
        "comment_id"
    ]
    other = post(client, "codehost-comment-mr", mr_id=mr_id, body="three").json()["comment_id"]

    record = json.loads((git_root / "mrs" / f"{mr_id}.json").read_text())
    assert first == second and other != first
    assert [c["body"] for c in record["comments"]] == ["two", "three"]
    assert post(client, "codehost-comment-mr", mr_id="nope", body="x").status_code == 404


def test_the_seed_step_makes_the_repo_read_only_for_everyone_but_its_owner(git_root):
    repo = git_root / "repo.git"

    entries = [repo, *repo.rglob("*")]
    assert all(not e.is_symlink() and not stat.S_IMODE(e.stat().st_mode) & 0o022 for e in entries)
    hook = repo / "hooks" / "pre-receive"
    assert hook.stat().st_mode & 0o111 and "symbolic-ref HEAD" in hook.read_text()
    assert (
        sh("log", "--format=%s", "main", cwd=repo).strip()
        == "Initial commit: the acme sample package"
    )


def test_seeding_again_keeps_the_commits_and_the_mrs(client, git_root):
    import asyncio
    import os

    from local_backend.seed import seed

    push_branch(git_root, "agent/HOOK-102-ab12cd34")
    open_mr(client)
    before = sh("rev-parse", "main", "agent/HOOK-102-ab12cd34", cwd=git_root / "repo.git")

    asyncio.run(seed(git_root, git_root.parent, os.getuid(), os.getuid()))

    assert sh("rev-parse", "main", "agent/HOOK-102-ab12cd34", cwd=git_root / "repo.git") == before
    assert len(list((git_root / "mrs").iterdir())) == 1

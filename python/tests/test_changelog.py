import subprocess

import pytest

import changelog
from changelog import Entry, parse_subject, render


def test_full_subject():
    e = parse_subject("feat(web): [#71] mark cache-only tickets, stale list note (#161)", "a" * 40)
    assert (e.category, e.scope, e.issues, e.pr, e.breaking) == ("feat", "web", [71], 161, False)
    assert e.message == "mark cache-only tickets, stale list note"


def test_no_issue_marker_and_no_scope():
    e = parse_subject("docs: [no-issue] point lab references at the operator repo (#142)")
    assert (e.category, e.scope, e.issues, e.pr) == ("docs", "", [], 142)
    e = parse_subject("fix: count usage of failed sessions (#153)")
    assert (e.category, e.message, e.pr) == ("fix", "count usage of failed sessions", 153)


def test_bracket_naming_the_pr_does_not_become_an_issue():
    e = parse_subject("feat(web): [#170,#12] add a thing (#170)")
    assert (e.issues, e.pr) == ([12], 170)


def test_capitalised_type_is_accepted():
    assert parse_subject("Docs: align the targets spec").category == "docs"


def test_breaking_bang():
    assert parse_subject("feat(api)!: [#9] rename the run id (#10)").breaking


def test_unknown_type_and_free_text_go_to_other():
    assert parse_subject("wip: half done").category == "other"
    e = parse_subject("Merge branch 'main' into x")
    assert (e.category, e.message) == ("other", "Merge branch 'main' into x")


def test_render_orders_sections_and_links():
    entries = [
        Entry("fix", "b", sha="b" * 40, scope="runner", pr=2),
        Entry("feat", "a", scope="web", pr=1, issues=[7]),
        Entry("feat", "api change", pr=3, breaking=True),
        Entry("other", "direct", sha="c" * 40),
    ]
    out = render(entries, "https://github.com/o/r")
    assert out.index("Breaking changes (1 change)") < out.index("Features (2 changes)")
    assert out.index("Features") < out.index("Fixes") < out.index("Other")
    assert (
        "- **web**: a ([#1](https://github.com/o/r/pull/1), issue [#7](https://github.com/o/r/issues/7))"
        in out
    )
    assert "- direct ([ccccccc](https://github.com/o/r/commit/" + "c" * 40 + "))" in out


def test_render_for_gitlab_links_the_commit_and_leaves_refs_as_text():
    entries = [
        Entry("feat", "a", sha="a" * 40, scope="web", pr=1, issues=[7]),
        Entry("fix", "b", sha="b" * 40),
    ]
    out = render(entries, "https://gitlab.com/g/r", links="gitlab")
    assert (
        "- **web**: a ([aaaaaaa](https://gitlab.com/g/r/-/commit/" + "a" * 40 + "), #1, issue #7)"
        in out
    )
    assert "- b ([bbbbbbb](https://gitlab.com/g/r/-/commit/" + "b" * 40 + "))" in out
    assert "/pull/" not in out and "/issues/" not in out


def test_render_without_a_url_has_no_links():
    out = render([Entry("feat", "a", pr=1)])
    assert "- a (#1)" in out and "](" not in out


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("git@github.com:AndoNorth/ai-atm-n8n.git", "https://github.com/AndoNorth/ai-atm-n8n"),
        ("https://github.com/o/r.git", "https://github.com/o/r"),
        ("/some/local/path.git", ""),
    ],
)
def test_repo_url(monkeypatch, remote, expected):
    monkeypatch.setattr(changelog, "run_git", lambda *a: remote)
    assert changelog.repo_url() == expected


def test_gitlab_repo_url_picks_the_gitlab_remote(monkeypatch):
    remotes = {
        "origin": "git@github.com:o/r.git",
        "mirror": "git@gitlab.com:g/sub/r.git",
    }

    def fake(*a):
        return "\n".join(remotes) if a == ("remote",) else remotes[a[-1]]

    monkeypatch.setattr(changelog, "run_git", fake)
    assert changelog.repo_url("gitlab") == "https://gitlab.com/g/sub/r"
    assert changelog.repo_url("github") == "https://github.com/o/r"
    del remotes["mirror"]
    assert changelog.repo_url("gitlab") == ""


def test_range_starts_after_the_latest_tag(tmp_path, monkeypatch):
    def git(*a):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    for subject, tag in [
        ("feat: one (#1)", "v0.1.0"),
        ("fix: two (#2)", None),
        ("docs: three (#3)", None),
    ]:
        git("commit", "-q", "--allow-empty", "-m", subject)
        if tag:
            git("tag", tag)
    git(
        "tag", "v0.10.0", "HEAD~1"
    )  # a version sort puts v0.10.0 above v0.1.0, a text sort would not
    monkeypatch.chdir(tmp_path)

    assert changelog.latest_tag() == "v0.10.0"
    assert [s for _, s in changelog.commits("v0.10.0", "HEAD")] == ["docs: three (#3)"]
    assert [s for _, s in changelog.commits(None, "HEAD")] == [
        "feat: one (#1)",
        "fix: two (#2)",
        "docs: three (#3)",
    ]

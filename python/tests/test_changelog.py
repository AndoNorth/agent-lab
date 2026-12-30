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


def test_render_without_a_url_has_no_links():
    out = render([Entry("feat", "a", pr=1)])
    assert "- a (#1)" in out and "](" not in out


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("git@github.com:AndoNorth/agent-lab.git", "https://github.com/AndoNorth/agent-lab"),
        ("https://github.com/o/r.git", "https://github.com/o/r"),
        ("/some/local/path.git", ""),
    ],
)
def test_repo_url(monkeypatch, remote, expected):
    monkeypatch.setattr(changelog, "run_git", lambda *a: remote)
    assert changelog.repo_url() == expected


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


# Subjects as they stand in this repo's history (git log --first-parent --format=%s), except REAL_PERF:
# main has no perf commit yet, so it is written in the same form.
REAL_FEAT = "feat(ci): [#183] check PR titles and squash merge by them (#184)"
REAL_FIX = "fix(n8n): [#175] read acceptance criteria under an Acceptance heading and add issue templates (#179)"
REAL_PERF = "perf(web): [no-issue] load the run list once (#190)"
REAL_DOCS = "docs(docs): [#182] record the metrics round 2 answers and their build stories"
REAL_CHORE = "chore(stack): [no-issue] move the deployment's run targets out of the repo"
REAL_REFACTOR = "refactor(factory): [#183] rename the project to agent-lab in its names, docs and workspace layer"


def bump(current, *subjects):
    return changelog.next_version(current, [parse_subject(s) for s in subjects])


@pytest.mark.parametrize(
    ("current", "subjects", "expected"),
    [
        ((0, 1, 0), [REAL_FIX], (0, 1, 1)),
        ((0, 1, 0), [REAL_PERF], (0, 1, 1)),
        ((0, 1, 0), [REAL_FEAT], (0, 2, 0)),
        ((1, 4, 2), [REAL_FEAT], (1, 5, 0)),
        ((1, 4, 2), [REAL_FIX, REAL_FEAT, REAL_DOCS], (1, 5, 0)),
        ((1, 4, 2), [REAL_FEAT, "feat(api)!: [#9] rename the run id (#10)"], (2, 0, 0)),
        # While 0.x a breaking change raises minor, so a pre-1.0 engine never jumps to 1.0.0 by accident.
        ((0, 3, 4), ["fix(api)!: [#9] change the run id (#10)"], (0, 4, 0)),
        ((0, 0, 0), [REAL_DOCS, REAL_FEAT], (0, 1, 0)),
    ],
)
def test_next_version_follows_the_highest_change(current, subjects, expected):
    assert bump(current, *subjects) == expected


@pytest.mark.parametrize(
    "subjects",
    [[], [REAL_DOCS, REAL_CHORE, REAL_REFACTOR], ["Merge branch 'main' into x", "wip: half done"]],
)
def test_next_version_is_none_without_a_release_worthy_change(subjects):
    assert bump((0, 1, 0), *subjects) is None


def test_version_tag_parsing():
    assert changelog.parse_version_tag("v1.20.3") == (1, 20, 3)
    assert changelog.parse_version_tag(None) == (0, 0, 0)
    with pytest.raises(ValueError):
        changelog.parse_version_tag("v1.2")


def _repo(tmp_path, steps):
    def git(*a):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    for subject, tag in steps:
        git("commit", "-q", "--allow-empty", "-m", subject)
        if tag:
            git("tag", tag)


def test_next_version_flag_reads_the_range_since_the_last_tag(tmp_path, monkeypatch, capsys):
    _repo(tmp_path, [(REAL_FEAT, "v0.4.0"), (REAL_FIX, None), (REAL_DOCS, None)])
    monkeypatch.chdir(tmp_path)

    assert changelog.main(["--next-version"]) == 0
    # The feat is before the tag, so only the fix counts.
    assert capsys.readouterr().out.strip() == "v0.4.1"


def test_next_version_flag_exits_3_when_only_docs_follow_the_tag(tmp_path, monkeypatch, capsys):
    _repo(tmp_path, [(REAL_FEAT, "v0.4.0"), (REAL_DOCS, None), (REAL_CHORE, None)])
    monkeypatch.chdir(tmp_path)

    assert changelog.main(["--next-version"]) == 3
    assert capsys.readouterr().out == ""


def test_the_first_release_from_untagged_history_is_0_1_0(tmp_path, monkeypatch, capsys):
    _repo(tmp_path, [(REAL_DOCS, None), (REAL_FEAT, None)])
    monkeypatch.chdir(tmp_path)

    assert changelog.main(["--next-version"]) == 0
    assert capsys.readouterr().out.strip() == "v0.1.0"

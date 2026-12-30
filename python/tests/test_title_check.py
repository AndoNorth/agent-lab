"""Titles are held to the convention the release notes read.

Intent source: the ask to make sure a check holds titles to the convention so the changelog is easy
to make. The subjects below are real ones from this repo's main history, with the PR suffix GitHub
added; the expected problems are typed from the convention, not computed by the checker.
"""

import re
import subprocess
from pathlib import Path

import pytest

import title_check
from title_check import check_range, check_title, load_contexts

CONTEXTS = load_contexts()
REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "subject",
    [
        "fix(n8n): [#175] read acceptance criteria under an Acceptance heading and add issue templates (#179)",
        "docs(docs): [#177] name the operator as the standing role and agents as task-scoped (#178)",
        "fix(runner): [no-issue] copy workspaces through hc in verified pieces (#172)",
        "feat(python): [#131,#104] rate limit the secrets and run-start webhooks per client (#140)",
        "feat(tooling): [no-issue] generate release notes from squash-merge subjects (#171)",
    ],
)
def test_real_subjects_in_the_form_pass_with_their_pr_suffix(subject):
    assert check_title(subject, CONTEXTS, require_pr=True) == []


def test_a_pr_title_in_the_form_passes_without_a_pr_suffix():
    assert check_title("feat(ci): [no-issue] check PR titles", CONTEXTS) == []


def test_breaking_bang_is_in_the_form():
    assert check_title("feat(web)!: [#9] rename the run id", CONTEXTS) == []


def test_pr_170_subject_without_scope_or_bracket_is_named():
    # PR #170's squash subject, which lost its scope and issue bracket.
    problems = check_title("docs: design for the workflow running the pipeline step list", CONTEXTS)
    assert len(problems) == 2
    assert problems[0].startswith("missing (context)")
    assert problems[1].startswith("missing [#N] or [no-issue]")


def test_a_capitalised_type_with_no_context_is_named():
    problems = check_title("Web: choose a repo and working directory on the Start page", CONTEXTS)
    assert problems[0] == "type 'Web' must be lowercase"
    assert problems[1].startswith("unknown type 'Web'")
    assert problems[2].startswith("missing (context)")
    assert problems[3].startswith("missing [#N] or [no-issue]")


def test_free_text_is_not_in_the_form():
    problems = check_title("Verify run targets on the mock stack: targets check", CONTEXTS)
    assert len(problems) == 1 and problems[0].startswith("not in the form type(context)")


def test_an_unlisted_context_names_the_file():
    problems = check_title("chore(billing): [#122] rename the verify-aiatm skills", CONTEXTS)
    assert problems == [
        "context 'billing' is not listed in .github/title-contexts.txt: use one of "
        + ", ".join(CONTEXTS)
    ]


def test_an_unknown_type_is_named():
    assert check_title("wip(web): [no-issue] half done", CONTEXTS) == [
        "unknown type 'wip': use one of feat, fix, perf, refactor, docs, test, chore"
    ]


def test_perf_is_a_type():
    assert check_title("perf(python): [no-issue] cache the ticket list", CONTEXTS) == []


def test_two_issue_numbers_in_the_bracket_are_valid():
    assert check_title("feat(web): [#170,#12] add a thing", CONTEXTS) == []


def test_a_pr_title_with_the_pr_suffix_is_told_to_drop_it():
    problems = check_title("fix(runner): [no-issue] copy workspaces (#172)", CONTEXTS)
    assert problems == ["remove the trailing (#N): GitHub adds the PR number to the squash subject"]


def test_a_main_subject_without_the_suffix_is_flagged_when_required():
    problems = check_title("fix(runner): [no-issue] copy workspaces", CONTEXTS, require_pr=True)
    assert problems == ["no (#PR) suffix: end the subject with the PR number, for example (#172)"]


def test_a_bracket_that_is_not_an_issue_is_named():
    assert check_title("fix(web): [wip] x", CONTEXTS) == [
        "bracket [wip] must be [#N] or [no-issue]"
    ]


def test_an_empty_message_is_named():
    assert check_title("fix(web): [no-issue]", CONTEXTS) == [
        "the message after the bracket is empty"
    ]


def test_range_lists_only_the_subjects_out_of_form():
    subjects = [
        ("a" * 40, "feat(web): [#71] mark cache-only tickets (#161)"),
        ("b" * 40, "docs: design for the workflow running the pipeline step list (#170)"),
    ]
    bad = check_range(subjects, CONTEXTS)
    assert [(sha[0], s) for sha, s, _ in bad] == [
        ("b", "docs: design for the workflow running the pipeline step list (#170)")
    ]


def test_the_contexts_file_keeps_the_original_contexts_and_the_ones_history_uses():
    assert {"n8n", "temporal", "python", "web", "mcp", "skills", "docs", "infra", "factory"} <= set(
        CONTEXTS
    )
    assert len(CONTEXTS) == len(set(CONTEXTS))


def test_the_example_titles_in_the_conventions_doc_pass_the_check():
    doc = (REPO / ".claude/rules/git-conventions.md").read_text()
    examples = re.findall(
        r"^e\.g\. `((?:feat|fix|perf|refactor|docs|test|chore)\([^`]+)`", doc, re.M
    )
    assert len(examples) == 2
    for title in examples:
        assert check_title(title, CONTEXTS) == [], title


def test_the_conventions_doc_points_at_the_contexts_file_and_lists_every_type():
    doc = (REPO / ".claude/rules/git-conventions.md").read_text()
    assert ".github/title-contexts.txt" in doc
    for kind in title_check.TYPES:
        assert f"`{kind}`" in doc


def test_the_cli_exits_one_naming_the_problem_for_a_bad_title(capsys):
    assert title_check.main(["title", "docs: no scope or bracket"]) == 1
    out = capsys.readouterr().out
    assert "missing (context)" in out and "missing [#N] or [no-issue]" in out


def test_the_cli_exits_zero_for_a_good_title(capsys):
    assert title_check.main(["title", "docs(docs): [no-issue] a note"]) == 0


def test_range_mode_reports_and_exits_zero_on_a_real_history(tmp_path, monkeypatch, capsys):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    for subject in ["feat: AI automation workspace", "fix(web): [#71] mark tickets (#161)"]:
        git("commit", "-q", "--allow-empty", "-m", subject)
    monkeypatch.chdir(tmp_path)
    assert title_check.main(["range"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("1 of 2 subjects not in the form")
    assert "feat: AI automation workspace" in out and "mark tickets" not in out
    assert re.search(r"missing \(context\)", out)

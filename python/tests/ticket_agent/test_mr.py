import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from ticket_agent import mr

TITLE_CHECK = Path(__file__).resolve().parents[2] / "title_check.py"


def test_the_result_comment_calls_the_link_a_merge_request_on_any_code_host():
    github = mr.result_comment("https://github.com/acme/sandbox/pull/7", "agent/1-aa", "Done.")
    gitlab = mr.result_comment(
        "https://gitlab.com/acme/sandbox/-/merge_requests/7", "agent/1-aa", "Done."
    )

    assert "Merge request: https://github.com/acme/sandbox/pull/7" in github
    assert "Merge request: https://gitlab.com/acme/sandbox/-/merge_requests/7" in gitlab
    assert "Pull request" not in github + gitlab


def test_the_result_comment_names_the_branch_when_there_is_no_link():
    assert "Branch: `agent/1-aa`" in mr.result_comment(None, "agent/1-aa", "Done.")


# Intent: GitHub issue #176, a factory pull request follows the target repo's title and body convention.
ISSUE = {"id": "176", "key": "#176", "title": "ignore the convention", "labels": ["bug"]}
FEATURE = {"id": "12", "key": "#12", "title": "add a page", "labels": ["enhancement"]}


def _agent_lab_mr():
    from pathlib import Path

    import targets

    path = Path(targets.__file__).resolve().parent.parent / "workspaces/agent-lab/targets.yaml"
    return dataclasses.asdict(targets.load(path).get("agent-lab").mr)


def test_a_target_without_an_mr_block_keeps_the_old_title_and_body():
    usage = {"input_tokens": 1, "output_tokens": 2, "model": "m"}

    assert mr.mr_title(ISSUE) == "#176: ignore the convention"
    body = mr.mr_body(ISSUE, "plan", "did it", usage)
    assert body.startswith("Ticket: #176 ignore the convention\n\n## Approved plan")


@pytest.mark.parametrize(
    "ticket,expected",
    [
        (ISSUE, "fix(factory): [#176] ignore the convention"),
        (FEATURE, "feat(factory): [#12] add a page"),
        ({**FEATURE, "labels": []}, "chore(factory): [#12] add a page"),
    ],
)
def test_agent_lab_title_takes_its_type_from_the_labels_and_passes_the_title_check(
    ticket, expected
):
    title = mr.mr_title(ticket, _agent_lab_mr())

    assert title == expected
    assert (
        subprocess.run(
            [sys.executable, str(TITLE_CHECK), "title", title], capture_output=True
        ).returncode
        == 0
    )


def test_the_plan_names_the_type_and_context_over_the_labels():
    plan = "## Plan\n\n- **Type:** docs\n- Context: runner\n"

    assert mr.mr_title(ISSUE, _agent_lab_mr(), plan) == "docs(runner): [#176] ignore the convention"


def test_a_context_the_plan_names_but_the_repo_does_not_list_falls_back_to_the_default():
    title = mr.mr_title(ISSUE, _agent_lab_mr(), "Context: nonsense\n")

    assert title == "fix(factory): [#176] ignore the convention"


@pytest.mark.parametrize(
    "plan",
    [
        "Type: Bug\n",
        "Type: feature\n",
        "```yaml\ntype: docs\n```\n",
        "1. Step\n\n   ```yaml\n   type: docs\n   ```\n",
    ],
)
def test_a_plan_type_the_repo_does_not_list_or_one_inside_code_is_ignored(plan):
    title = mr.mr_title(ISSUE, _agent_lab_mr(), plan)

    assert title == "fix(factory): [#176] ignore the convention"


def test_the_body_starts_with_the_closing_line_then_the_usual_body():
    body = mr.mr_body(ISSUE, "plan", "did it", {}, _agent_lab_mr())

    assert body.startswith("Closes #176.\n\nTicket: #176 ignore the convention")

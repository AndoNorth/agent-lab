from ticket_agent import mr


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

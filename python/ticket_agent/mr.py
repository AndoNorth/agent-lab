"""Text of the merge request and the ticket comments. Pure functions, so the workflow can call them."""

MARKER = "<!-- ticket-agent run={run_id} kind={kind} -->"


def marker(run_id: str, kind: str) -> str:
    """The hidden marker a comment carries so a retry updates it instead of adding a second one."""
    return MARKER.format(run_id=run_id, kind=kind)


def mr_title(ticket: dict) -> str:
    return f"{ticket['key']}: {ticket['title']}"


def ticket_link(ticket: dict) -> str:
    # The link is built from Ticket.url so it works for any tracker. No auto-close keyword is written,
    # so merging the PR never closes the issue.
    return f"[{ticket['key']}]({ticket['url']})" if ticket.get("url") else ticket["key"]


def mr_body(ticket: dict, plan_md: str, summary: str, usage: dict) -> str:
    tokens = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    return "\n".join(
        [
            f"Ticket: {ticket_link(ticket)} {ticket['title']}",
            "",
            "## Approved plan",
            "",
            plan_md.strip(),
            "",
            "## What the agent did",
            "",
            summary.strip() or "No summary.",
            "",
            f"Model: `{usage.get('model') or 'n/a'}` - {tokens:,} tokens "
            f"({usage.get('input_tokens', 0):,} in, {usage.get('output_tokens', 0):,} out)",
        ]
    )


def rework_comment(round_no: int, feedback: str, summary: str, commits: int) -> str:
    return (
        f"**Rework {round_no}**\n\nReviewer feedback: {feedback}\n\n{summary.strip()}\n\n"
        f"The branch now has {commits} commit{'s' if commits != 1 else ''}."
    )


def result_comment(mr_url: str | None, branch: str, summary: str) -> str:
    link = f"Merge request: {mr_url}" if mr_url else f"Branch: `{branch}`"
    return f"The ticket agent opened a merge request.\n\n{link}\n\n{summary.strip()}"

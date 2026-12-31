"""Text of the merge request and the ticket comments. Pure functions, so the workflow can call them."""

import re

MARKER = "<!-- ticket-agent run={run_id} kind={kind} -->"


def marker(run_id: str, kind: str) -> str:
    """The hidden marker a comment carries so a retry updates it instead of adding a second one."""
    return MARKER.format(run_id=run_id, kind=kind)


_TYPE = re.compile(r"[a-z]{2,10}")
_CONTEXT = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
# A line of the approved plan such as `Type: fix`, `- **Context:** runner` or `context: runner`.
_PLAN_FIELD = re.compile(
    r"^[\s>*_-]*(type|context)[\s*_]*:[\s*_`]*([^\s*_`]+)[\s*_`]*$", re.I | re.M
)


_FENCE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1", re.S | re.M)


def _plan_fields(plan_md: str) -> dict[str, str]:
    """The first `Type:` and `Context:` lines, ignoring code blocks (a quoted `type: str` is code, not a choice)."""
    found: dict[str, str] = {}
    for kind, value in _PLAN_FIELD.findall(_FENCE.sub("", plan_md or "")):
        found.setdefault(kind.lower(), value.lower())
    return found


def _number(ticket: dict) -> str:
    """The issue number: the id when it is all digits, else the digits of the key."""
    ident = str(ticket.get("id", ""))
    return ident if ident.isdigit() else re.sub(r"\D", "", str(ticket["key"]))


def _mr_values(ticket: dict, fmt: dict, plan_md: str) -> dict[str, str]:
    """The placeholder values: type and context from the plan, else the labels (type only), else the target's defaults.

    A value the plan names that does not fit (an unlisted type or context) is skipped, so the title still passes the target's check."""
    plan = _plan_fields(plan_md)
    kind = plan.get("type", "")
    types = fmt.get("types") or ()
    if not (kind in types if types else _TYPE.fullmatch(kind)):
        kind = ""
    if not kind:
        by_label = dict(fmt.get("label_types") or {})
        labels = [str(label).lower() for label in ticket.get("labels") or ()]
        kind = next((by_label[label] for label in labels if label in by_label), "")
    context = plan.get("context", "")
    contexts = fmt.get("contexts") or ()
    if not (context in contexts if contexts else _CONTEXT.fullmatch(context)):
        context = ""
    return {
        "key": str(ticket["key"]),
        "number": _number(ticket),
        "title": str(ticket["title"]),
        "type": kind or fmt.get("default_type", ""),
        "context": context or fmt.get("default_context", ""),
    }


def mr_title(ticket: dict, fmt: dict | None = None, plan_md: str = "") -> str:
    """The merge request title: the target's template when it has one, else `KEY: title`."""
    if not fmt:
        return f"{ticket['key']}: {ticket['title']}"
    return fmt["title"].format(**_mr_values(ticket, fmt, plan_md))


def ticket_link(ticket: dict) -> str:
    # The link is built from Ticket.url so it works for any tracker. No auto-close keyword is written,
    # so merging the PR never closes the issue.
    return f"[{ticket['key']}]({ticket['url']})" if ticket.get("url") else ticket["key"]


def mr_body(ticket: dict, plan_md: str, summary: str, usage: dict, fmt: dict | None = None) -> str:
    tokens = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    prefix = fmt["body_prefix"].format(**_mr_values(ticket, fmt, plan_md)) if fmt else ""
    return "\n".join(
        [
            *([prefix, ""] if prefix else []),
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


# GitHub refuses a comment over 65,536 characters, and Jira's limit is higher, so the saved spec stays well under it.
SPEC_COMMENT_LIMIT = 30000


def spec_comment(run_id: str, template: str, spec_md: str) -> str:
    """The ticket comment a spec-only run leaves: the approved spec, and the run it is kept in, which a later run reads."""
    body = spec_md.strip()
    if len(body) > SPEC_COMMENT_LIMIT:
        body = (
            body[:SPEC_COMMENT_LIMIT].rstrip()
            + f"\n\n(Cut here. The whole spec is in run `{run_id}`.)"
        )
    return (
        f"The ticket agent wrote a spec for this ticket in run `{run_id}` ({template} template). "
        "A later run on this ticket starts from it and skips the shaping.\n\n"
        f"{body}"
    )


def result_comment(mr_url: str | None, branch: str, summary: str) -> str:
    link = f"Merge request: {mr_url}" if mr_url else f"Branch: `{branch}`"
    return f"The ticket agent opened a merge request.\n\n{link}\n\n{summary.strip()}"

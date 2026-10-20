"""JIRA work items as acli prints them, mapped to the neutral Ticket of the port contract."""

import re

# The fields every read asks acli for. The acceptance criteria field is site specific, so it is added by name.
BASE_FIELDS = ("summary", "description", "labels", "issuetype", "priority", "project", "status")
_CRITERIA_HEADING = re.compile(r"^#*\s*\**acceptance criteria\**:?\s*$", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.*\S)\s*$")


def adf_to_markdown(node: object) -> str:
    """Atlassian Document Format to markdown. A plain string (an older description) passes through."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    kind = node.get("type")
    children = node.get("content") or []
    attrs = node.get("attrs") or {}
    if kind == "text":
        return str(node.get("text", ""))
    if kind == "hardBreak":
        return "\n"
    if kind in ("mention", "emoji", "status"):
        return str(attrs.get("text") or attrs.get("shortName") or "")
    if kind == "inlineCard":
        return str(attrs.get("url") or "")
    if kind in ("bulletList", "orderedList"):
        lines = []
        for number, item in enumerate(children, start=1):
            marker = f"{number}." if kind == "orderedList" else "-"
            text = adf_to_markdown(item).strip().replace("\n", "\n  ")
            lines.append(f"{marker} {text}")
        return "\n".join(lines)
    if kind == "codeBlock":
        return "```\n" + "".join(adf_to_markdown(c) for c in children) + "\n```"
    inner = "".join(adf_to_markdown(c) for c in children)
    if kind == "heading":
        return "#" * int(attrs.get("level") or 1) + " " + inner
    if kind in ("doc", "blockquote", "panel", "tableCell", "tableHeader", "tableRow", "table"):
        sep = "\n\n" if kind == "doc" else "\n"
        return sep.join(t for t in (adf_to_markdown(c) for c in children) if t)
    return inner


def criteria_from_text(markdown: str) -> list[str]:
    """The bullets under an "Acceptance criteria" heading or line, for a site that keeps them in the description."""
    found: list[str] = []
    inside = False
    for line in markdown.splitlines():
        if _CRITERIA_HEADING.match(line.strip()):
            inside = True
        elif inside:
            bullet = _BULLET.match(line)
            if bullet:
                found.append(bullet.group(1))
            elif line.strip() and not found:
                continue
            elif line.strip():
                break
    return found


def _criteria(fields: dict, description: str, field: str | None) -> list[str]:
    value = fields.get(field) if field else None
    if isinstance(value, list):
        return [str(v) for v in value if v]
    if isinstance(value, str | dict) and value:
        text = adf_to_markdown(value)
        return [m.group(1) for line in text.splitlines() if (m := _BULLET.match(line))] or [text]
    return criteria_from_text(description)


def issues_of(payload: object) -> list[dict]:
    """The work items in the output of `acli ... search --json`, which is a list or an object holding one."""
    if isinstance(payload, dict):
        payload = payload.get("issues", payload.get("workItems", []))
    return [i for i in payload if isinstance(i, dict)] if isinstance(payload, list) else []


def to_ticket(
    item: dict,
    *,
    site_url: str | None,
    acceptance_field: str | None,
    summary_only: bool,
    status_map: dict[str, str] | None = None,
    team_field: str | None = None,
) -> dict:
    """The neutral Ticket (or TicketSummary). The JIRA key is both the id and the display key. `status` is the JIRA
    status read through `status_map` (null when it is not mapped, so no state is invented), and `tracker_status` is
    JIRA's own word for it, which a person compares with the board."""
    fields = item.get("fields") or {}
    key = str(item["key"])
    description = adf_to_markdown(fields.get("description"))
    status = fields.get("status")
    jira_status = (status.get("name") if isinstance(status, dict) else status) or None
    ticket = {
        "id": key,
        "key": key,
        "title": str(fields.get("summary") or key),
        "url": f"{site_url.rstrip('/')}/browse/{key}" if site_url else None,
        "status": (status_map or {}).get(jira_status) if jira_status else None,
        "labels": [str(label) for label in fields.get("labels") or []],
        "type": (fields.get("issuetype") or {}).get("name") or "Task",
        "project": (fields.get("project") or {}).get("key") or key.split("-")[0],
        "read_only": True,
    }
    if jira_status:
        ticket["tracker_status"] = str(jira_status)
    team = fields.get(team_field) if team_field else None
    team_name = team.get("name") or team.get("title") if isinstance(team, dict) else team
    if team_name:
        ticket["team"] = str(team_name)
    priority = (fields.get("priority") or {}).get("name")
    # JIRA's "Not Set" is the absence of a priority, so the page hides it like any other absent optional field.
    if priority and priority != "Not Set":
        ticket["priority"] = priority
    if not summary_only:
        ticket["body"] = description
        ticket["acceptance_criteria"] = _criteria(fields, description, acceptance_field)
    return ticket

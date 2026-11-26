"""The prompt of an investigate job: the ticket, the pinned commit and the shape of `investigation.md`.

The engine fixes the shape because it validates it. What the session looks for, and how it reasons, comes from the
workspace agent definition the session runs under.
"""

_FORMAT = """Reply with the contents of investigation.md and nothing else, with no code fence around it.
It starts with a front matter block:

---
tag: <one short label for the kind of change, for example bug or feature>
size: small | medium | large
base_sha: {sha}
candidates: [<paths of the files most likely to change>]
---

After the front matter write the findings in markdown. Cite code as `path:line`. End with an "Unknowns" section that
lists what you could not establish from the code."""


def build_investigate_prompt(
    ticket: dict,
    base_sha: str,
    feedback: str | None,
    previous: str | None,
    errors: list[str] | None,
) -> str:
    criteria = "\n".join(f"- {c}" for c in ticket.get("acceptance_criteria") or [])
    parts = [
        "You are investigating a ticket against the repository in the current directory, which is checked out at "
        f"commit {base_sha}. You may read it with Read, Glob and Grep, and nothing else: do not edit any file. "
        "Do not write a plan or code. Report what the code does today and what the ticket would touch. "
        "The file .factory/in-flight.json lists the other runs in flight, read it before you answer.",
        f"Ticket {ticket.get('key') or ticket.get('id')}: {ticket.get('title', '')}\n\n{ticket.get('body') or ''}".strip(),
    ]
    if criteria:
        parts.append(f"Acceptance criteria:\n{criteria}")
    if feedback:
        parts.append(f"The reviewer sent the earlier findings back, address this:\n{feedback}")
    if errors:
        parts.append(
            "Your earlier reply was refused:\n"
            + "\n".join(f"- {e}" for e in errors)
            + "\nReply again with a corrected investigation.md.\n\nYour earlier reply:\n"
            + (previous or "")
        )
    parts.append(_FORMAT.format(sha=base_sha))
    return "\n\n".join(parts)

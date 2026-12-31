"""The prompt of an investigate job: the ticket, the pinned commit and the shape of `investigation.md`.

The engine fixes the shape because it validates it. What the session looks for, and how it reasons, comes from the
workspace agent definition the session runs under.
"""

from agent_runner.refusal import refusal_note

_FORMAT = """Write your findings to the file .factory/out/investigation.md with the Write tool, and write no other file.
The file starts with a front matter block:

---
tag: <one short label for the kind of change, for example bug or feature>
size: small | medium | large
base_sha: {sha}
candidates: [<paths of the files most likely to change>]
---

After the front matter write the findings in markdown. Cite code as `path:line`. End with an "Unknowns" section that
lists what you could not establish from the code.

When the file is written, reply with one short sentence. Only the file is read, never your reply."""


def build_investigate_prompt(
    ticket: dict,
    base_sha: str,
    feedback: str | None,
    errors: dict[str, list[str]] | None,
) -> str:
    criteria = "\n".join(f"- {c}" for c in ticket.get("acceptance_criteria") or [])
    parts = [
        "You are investigating a ticket against the repository in the current directory, which is checked out at "
        f"commit {base_sha}. You may read it with Read, Glob and Grep, and the only file you may write is .factory/out/investigation.md. "
        "Do not write a plan or code. Report what the code does today and what the ticket would touch. "
        "The file .factory/in-flight.json lists the other runs in flight, read it before you answer.",
        f"Ticket {ticket.get('key') or ticket.get('id')}: {ticket.get('title', '')}\n\n{ticket.get('body') or ''}".strip(),
    ]
    if criteria:
        parts.append(f"Acceptance criteria:\n{criteria}")
    if feedback:
        parts.append(f"The reviewer sent the earlier findings back, address this:\n{feedback}")
    if errors:
        parts.append(refusal_note(errors))
    parts.append(_FORMAT.format(sha=base_sha))
    return "\n\n".join(parts)

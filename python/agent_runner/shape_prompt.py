"""The prompt of a shape job: the decisions a person has to make, and the spec that follows from the answers.

The engine fixes the files' format because it validates it. The reasoning and the content of the spec come from the
workspace agent definition the session runs under.
"""

from agent_runner.refusal import refusal_note

_FORMAT = """Write these files into .factory/out/ with the Write tool, and write no other file:

.factory/out/decisions.json
{{"destination": "<what the change is for, one sentence>",
  "decisions": [{{"id": "d1", "title": "...", "why": "...",
                  "options": [{{"id": "a", "label": "...", "tradeoff": "..."}}, {{"id": "b", "label": "..."}}],
                  "recommended": "a", "status": "open | closed", "answer": null}}],
  "decided": [{{"title": "...", "gist": "..."}}],
  "fog": ["<a question not yet sharp enough to decide>"],
  "adr_candidates": []}}

.factory/out/spec.md
---
factory:
  domains: [<one or more>]
  profile: backend | full-stack | docs
  hot_reload: true | false
  needs: []
  sensitivity: normal
  validation: <the strategy, not a test plan>
---
<the spec, in markdown>

A decision may carry `"visual": {{"artifact": "visual-<id>.html"}}`, a small self-contained HTML picture that helps
a person choose (a diagram or a mock). If it does, also write .factory/out/visual-<id>.html, one file per visual,
holding the whole document. It is shown in a frame with no scripts and no network: use inline CSS and inline
SVG only. Leave `visual` out when words are enough.

Rules for decisions.json: at most ten decisions are open, every decision has at least two options, and `recommended`
names one of them. The recommendation is only a proposal: you never answer a decision yourself.

When the files are written, reply with one short sentence. Only the files are read, never your reply."""

_ANSWERS = (
    "A person answered some decisions in .factory/answers.json (the newest round is the last version). Close every "
    "answered decision (status closed, with its answer), fold the answers into the spec, and keep every decision "
    "nobody answered open. You may promote fog entries that the answers made sharp into new open decisions. "
    "Never close a decision that has no answer."
)
_REVISE = (
    "The spec gate sent the spec back, and the reviewer's words are in .factory/feedback.json. Revise the spec to "
    "address them. Open no new decisions, and keep the closed ones as they are."
)


def build_shape_prompt(
    ticket: dict,
    base_sha: str,
    answered: bool,
    revise: bool,
    errors: dict[str, list[str]] | None,
) -> str:
    parts = [
        "You are shaping a ticket into a spec, from the investigation in .factory/investigation.md, against the "
        f"repository in the current directory, which is checked out at commit {base_sha}. You may read it with "
        "Read, Glob and Grep, and you may write only the files under .factory/out. Do not write code.",
        f"Ticket {ticket.get('key') or ticket.get('id')}: {ticket.get('title', '')}\n\n{ticket.get('body') or ''}".strip(),
    ]
    if revise:
        parts.append(_REVISE)
    elif answered:
        parts.append(_ANSWERS)
    else:
        parts.append(
            "This is the first round. Open the decisions a person has to make before this can be built, and write "
            "the spec as far as the code and the investigation settle it."
        )
    if errors:
        parts.append(refusal_note(errors))
    parts.append(_FORMAT)
    return "\n\n".join(parts)

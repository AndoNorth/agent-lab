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
                  "recommended": "a", "reason": "<one line why>",
                  "ratings": {{"impact": 1-5, "undo_cost": 1-5, "uncertainty": 1-5}},
                  "reverses": false, "touches": false, "ticket_asks": false, "approaches": false,
                  "status": "open | closed", "answer": null}},
                 {{"id": "d2", "title": "...", "fact": true, "citation": "path/file.py:12 | ADR-3 | ticket",
                  "ratings": {{"impact": 1, "undo_cost": 1, "uncertainty": 1}}, "status": "closed", "answer": "..."}}],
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

Rules for decisions.json: list every decision the build depends on, small ones too. Rate each from 1 to 5: impact
(how much of the build depends on it), undo_cost (how costly it is to change after the build starts) and uncertainty
(how little the ticket and the code settle it). The engine scores them and decides which a person is asked and which
the agent settles by its recommendation, so you never choose that. Set `reverses` when it reverses an ADR or an
intent entry, `touches` for credentials or security, `ticket_asks` when the ticket itself asks it, and `approaches`
for the superpowers template's approaches decision. A decision that a citation settles is a `fact`: give it the
citation and its answer, and no options. Every other decision has at least two options, `recommended` names one of
them and `reason` says why in one line, citing a file line, an ADR or the ticket where you can. The recommendation is
only a proposal: you never answer a decision yourself.

When the files are written, reply with one short sentence. Only the files are read, never your reply."""

# What each spec template asks of the session. Both write the same files, so these words change how the decisions and
# the spec are composed and never the format above. The workspace's `spec-templates/<id>.md` holds the full template.
_TEMPLATES = {
    "decision-cards": (
        "Spec template: decision cards. Follow spec-templates/decision-cards.md in the AI workspace when it is there. "
        "Lead the spec with its answer in one short summary, then the decisions. Give each option a tradeoff on "
        "named qualities where high is better, with a few words for each. Tag the recommended option and the option "
        "that is as built. Keep each reason to one line."
    ),
    "superpowers": (
        "Spec template: superpowers spec. Follow spec-templates/superpowers.md and the superpowers-spec skill in the "
        "AI workspace when they are there. The spec covers intent, goals, non-goals, anti-goals, constraints, the "
        "approaches considered and the chosen design, and no plan breakdown: the build plans from the approved spec. "
        "The approaches are your first decision, with `approaches` set and one option for each approach. Sort every "
        "other question by who owns it: already answered in the ticket or the code is a fact with its citation, "
        "minor and the builder's own is a decision the engine leaves to the agent, and the person's call is an open "
        "decision with its recommendation."
    ),
}

_FIGURES = (
    "A figure is a draw.io diagram you write as .factory/out/figure-<id>.drawio (draw.io XML, `<mxfile>` with "
    "`mxCell` elements, as the drawio skill in the AI workspace directs), with <id> in lowercase letters, digits "
    'and dashes. List each in decisions.json as `"figures": [{"id": "<id>", "title": "..."}]` and '
    "write one file for each figure you list, always the whole of the spec's figures: copy the ones you keep "
    "unchanged from .factory/, where the figures of the last version are. Draw a figure for a part of the design "
    "that has a flow, a state or a layout, and none otherwise. The engine exports each to an image, so you never "
    "write one, and an image over 256 KiB is refused, so keep a figure to what a person reads at a glance. "
    "When .factory/answers.json has `figure_notes`, a person wrote those words on the figure named, and "
    "you redraw that figure to match them and keep it listed."
)
_ANSWERS = (
    "A person answered some decisions in .factory/answers.json (the newest round is the last version) or, "
    "in auto mode, the agent's review did. Close every answered decision (status closed, with its answer), fold the "
    "answers into the spec, and keep every decision nobody answered open. Keep every decision you listed before, "
    "rated again if the answers changed what is at stake. You may promote fog entries that the answers made sharp into new open decisions. "
    "Never close a decision that has no answer."
)
_REOPENED = (
    "When .factory/reopens.json is there, a person reopened the decisions it names. Keep each of them in your "
    "decisions with its options and recommendation, and weigh again what they may have disagreed with. The engine "
    "asks them again; do not close them yourself."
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
    spec_template: str | None = None,
    figures: bool = False,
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
    parts.append(_REOPENED)
    if spec_template:
        parts.append(_TEMPLATES[spec_template])
    if figures:
        parts.append(_FIGURES)
    if errors:
        parts.append(refusal_note(errors))
    parts.append(_FORMAT)
    return "\n\n".join(parts)

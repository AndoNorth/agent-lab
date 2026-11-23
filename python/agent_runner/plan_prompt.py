import json

_FORMAT = (
    'Reply with one JSON object and nothing else: {"outcome": "plan", "plan_md": "<markdown plan>", '
    '"confidence": "high" | "medium" | "low"}.'
)
_ASK = (
    ' If the ticket is too unclear to plan, reply instead with {"outcome": "questions", "questions": '
    '[{"text": "<one question>"}]} and ask at most three.'
)
_NO_ASK = " You must not ask questions: state your assumptions in the plan."


def format_answers(answers: list[dict]) -> str:
    """One line per answered question, from the stored `{question, answer}` shape."""
    lines = []
    for a in answers:
        q, ans = a.get("question"), a.get("answer")
        lines.append(f"- {q}: {ans}" if q and ans else f"- {q or ans}")
    return "\n".join(lines)


def build_plan_prompt(
    ticket: dict,
    digest: dict,
    feedback: str | None,
    answers: list[dict] | None,
    allow_questions: bool,
) -> str:
    criteria = "\n".join(f"- {c}" for c in ticket.get("acceptance_criteria") or [])
    parts = [
        "You are planning a change to the repository in the current directory. You may read it "
        "with Read, Glob and Grep, and nothing else: do not edit any file. Write an implementation plan, not code.",
        f"Ticket {ticket.get('key') or ticket.get('id')}: {ticket.get('title', '')}\n\n{ticket.get('body') or ''}".strip(),
    ]
    if criteria:
        parts.append(f"Acceptance criteria:\n{criteria}")
    if files := digest.get("files"):
        parts.append("Files in the repository:\n" + "\n".join(f"- {f}" for f in files))
    if digest.get("readme"):
        parts.append(f"README:\n{digest['readme']}")
    for snip in digest.get("snippets") or []:
        parts.append(f"{snip.get('path')}:\n{snip.get('text')}")
    if feedback:
        parts.append(f"The reviewer rejected the earlier plan, address this:\n{feedback}")
    if answers:
        parts.append("Answers to your earlier questions:\n" + format_answers(answers))
    parts.append(_FORMAT + (_ASK if allow_questions else _NO_ASK))
    return "\n\n".join(parts)


def _objects(text: str):
    decoder, pos = json.JSONDecoder(), 0
    while (i := text.find("{", pos)) >= 0:
        try:
            obj, end = decoder.raw_decode(text, i)
        except ValueError:
            pos = i + 1
            continue
        pos = end
        if isinstance(obj, dict):
            yield obj


def _decode(text: str) -> dict | None:
    """The first object that looks like an answer, else the first object at all."""
    first = None
    for obj in _objects(text):
        if "outcome" in obj or "plan_md" in obj:
            return obj
        if first is None:
            first = obj
    return first


def parse_plan_reply(text: str) -> dict:
    """A plan or the questions a session asked, from whatever it printed. Prose becomes the plan, and this never raises."""
    try:
        obj = _decode(text) or {}
        if obj.get("outcome") == "questions" and isinstance(obj.get("questions"), list):
            questions = [
                q if isinstance(q, dict) else {"text": q}
                for q in obj["questions"]
                if isinstance(q, dict) or (isinstance(q, str) and q.strip())
            ]
            if questions:
                return {"outcome": "questions", "questions": questions}
        if isinstance(obj.get("plan_md"), str) and obj["plan_md"].strip():
            return {
                "outcome": "plan",
                "plan_md": obj["plan_md"],
                "confidence": "medium"
                if obj.get("confidence") in (None, "")
                else str(obj["confidence"]),
            }
    except Exception:  # shortcut: any odd shape falls back to the raw text
        pass
    return {
        "outcome": "plan",
        "plan_md": str(text).strip() or "(the session gave no plan)",
        "confidence": "low",
    }

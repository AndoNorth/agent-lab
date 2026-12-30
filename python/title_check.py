"""Hold PR titles and commit subjects to the convention the release notes are built from.

The pattern is owned by changelog.py (SUBJECT_RE, BRACKET_RE, PR_SUFFIX_RE, CATEGORIES); this module
adds the stricter rule a new title must meet and says in words what is wrong.

    python3 python/title_check.py title "feat(web): [#71] mark stale tickets"   # exit 1 if wrong
    python3 python/title_check.py range --start <ref> --end HEAD                # lists, always exit 0
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from changelog import BRACKET_RE, CATEGORIES, PR_SUFFIX_RE, SUBJECT_RE, commits, latest_tag

CONTEXTS_FILE = Path(__file__).resolve().parent.parent / ".github" / "title-contexts.txt"
TYPES = [t for t in CATEGORIES if t != "other"]
# [no-issue], or one or more issue numbers: [#12] or [#12,#7].
ISSUE_BRACKET_RE = re.compile(r"^(?:no-issue|#\d+(?:\s*,\s*#\d+)*)$")


def load_contexts(path: Path = CONTEXTS_FILE) -> list[str]:
    lines = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line]


def check_title(title: str, contexts: list[str], *, require_pr: bool = False) -> list[str]:
    """What is wrong with a title, in words. An empty list means it is in the form.

    A PR title carries no `(#PR)`: GitHub appends it when it writes the squash subject, and a merge that
    sends its own commit title must end it with ` (#N)`. A subject read from main
    (require_pr) must have it.
    """
    text = title.strip()
    problems: list[str] = []
    has_pr = bool(PR_SUFFIX_RE.search(text))
    if has_pr:
        text = PR_SUFFIX_RE.sub("", text)
        if not require_pr:
            problems.append(
                "remove the trailing (#N): GitHub adds the PR number to the squash subject"
            )
    elif require_pr:
        problems.append("no (#PR) suffix: end the subject with the PR number, for example (#172)")

    m = SUBJECT_RE.match(text)
    if not m:
        return problems + [
            "not in the form type(context): [#N] message, for example feat(web): [no-issue] add a page"
        ]

    kind = m.group("type")
    if kind != kind.lower():
        problems.append(f"type '{kind}' must be lowercase")
    if kind.lower() not in TYPES:
        problems.append(f"unknown type '{kind}': use one of {', '.join(TYPES)}")

    scope = m.group("scope")
    if not scope:
        problems.append(f"missing (context) after the type: use one of {', '.join(contexts)}")
    elif scope not in contexts:
        problems.append(
            f"context '{scope}' is not listed in .github/title-contexts.txt: use one of {', '.join(contexts)}"
        )

    rest = m.group("rest").strip()
    bracket = BRACKET_RE.match(rest)
    if not bracket:
        problems.append("missing [#N] or [no-issue] before the message")
    else:
        if not ISSUE_BRACKET_RE.match(bracket.group("body").strip()):
            problems.append(f"bracket [{bracket.group('body')}] must be [#N] or [no-issue]")
        rest = rest[bracket.end() :]
    if not rest.strip():
        problems.append("the message after the bracket is empty")
    return problems


def check_range(
    subjects: list[tuple[str, str]], contexts: list[str]
) -> list[tuple[str, str, list[str]]]:
    """(sha, subject, problems) for each subject not in the form."""
    bad = []
    for sha, subject in subjects:
        problems = check_title(subject, contexts, require_pr=True)
        if problems:
            bad.append((sha, subject, problems))
    return bad


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Check titles against the commit convention.")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("title", help="check one PR title; exit 1 if it is wrong")
    t.add_argument("title")
    r = sub.add_parser("range", help="list subjects not in the form; always exit 0")
    r.add_argument("--start", help="exclusive start ref (default: the highest v* tag, else all)")
    r.add_argument("--end", default="HEAD")
    args = p.parse_args(argv)
    contexts = load_contexts()

    if args.cmd == "title":
        problems = check_title(args.title, contexts)
        if not problems:
            print("PR title is in the form.")
            return 0
        print(f"PR title is not in the form: {args.title!r}")
        for problem in problems:
            print(f"  - {problem}")
        print("See .claude/rules/git-conventions.md.")
        return 1

    start = args.start or latest_tag()
    subjects = commits(start, args.end)
    bad = check_range(subjects, contexts)
    print(f"{len(bad)} of {len(subjects)} subjects not in the form")
    for sha, subject, problems in bad:
        print(f"{sha[:7]} {subject}")
        for problem in problems:
            print(f"    - {problem}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

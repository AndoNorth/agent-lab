"""Release notes from git history, for the squash-merge subjects this repo's conventions produce.

A subject reads `type(context)!: [#N] message (#PR)`, or `[no-issue]` in place of the issue.
Notes are written to stdout or a file and are never committed: they live in the GitHub Release body,
and a markdown copy is regenerated from git whenever one is needed.

    python3 python/changelog.py                      # last v* tag to HEAD, or the whole history
    python3 python/changelog.py --start v0.1.0 --end v0.2.0
    python3 python/changelog.py --next-version       # the version the subjects since the last tag call for
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field

# Display order. A type not listed here lands in "other".
CATEGORIES = {
    "feat": "Features",
    "fix": "Fixes",
    "perf": "Performance",
    "refactor": "Refactors",
    "docs": "Documentation",
    "test": "Tests",
    "chore": "Chores",
    "other": "Other",
}

SUBJECT_RE = re.compile(
    r"^(?P<type>[A-Za-z]+)(?:\((?P<scope>[^)]+)\))?(?P<bang>!)?:\s*(?P<rest>.*)$", re.DOTALL
)
BRACKET_RE = re.compile(r"^\[(?P<body>[^\]]*)\]\s*")
PR_SUFFIX_RE = re.compile(r"\s*\(#(?P<pr>\d+)\)\s*$")


@dataclass
class Entry:
    category: str
    message: str
    sha: str = ""
    scope: str = ""
    breaking: bool = False
    issues: list[int] = field(default_factory=list)
    pr: int | None = None


def parse_subject(subject: str, sha: str = "") -> Entry:
    """Split a commit subject into its category, scope, issue and PR references and message."""
    text = subject.strip()
    pr = None
    if m := PR_SUFFIX_RE.search(text):
        pr = int(m.group("pr"))
        text = text[: m.start()]

    m = SUBJECT_RE.match(text)
    if not m:
        return Entry("other", text, sha=sha, pr=pr)

    kind = m.group("type").lower()
    category = kind if kind in CATEGORIES else "other"
    rest = m.group("rest").strip()
    issues: list[int] = []
    if b := BRACKET_RE.match(rest):
        issues = [int(n) for n in re.findall(r"#(\d+)", b.group("body"))]
        rest = rest[b.end() :]
    # A title that carries the PR number in its bracket ([#PR,#issue]) names the PR once, not as an issue.
    if pr is not None and pr in issues:
        issues.remove(pr)
    return Entry(
        category=category,
        message=rest.strip(),
        sha=sha,
        scope=m.group("scope") or "",
        breaking=bool(m.group("bang")),
        issues=issues,
        pr=pr,
    )


VERSION_TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def parse_version_tag(tag: str | None) -> tuple[int, int, int]:
    """(major, minor, patch) of a vX.Y.Z tag; no tag is 0.0.0, so the first feat gives 0.1.0."""
    if tag is None:
        return (0, 0, 0)
    m = VERSION_TAG_RE.match(tag)
    if not m:
        raise ValueError(f"not a vX.Y.Z tag: {tag}")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def next_version(
    current: tuple[int, int, int], entries: list[Entry]
) -> tuple[int, int, int] | None:
    """The version the subjects call for, or None when none of them is release-worthy.

    A `!` raises major, or minor while major is 0; feat raises minor; fix and perf raise patch. The highest
    wins. Other types (docs, refactor, test, chore) and subjects not in the form never release on their own.
    """
    major, minor, patch = current
    if any(e.breaking for e in entries):
        return (major, minor + 1, 0) if major == 0 else (major + 1, 0, 0)
    if any(e.category == "feat" for e in entries):
        return (major, minor + 1, 0)
    if any(e.category in ("fix", "perf") for e in entries):
        return (major, minor, patch + 1)
    return None


def run_git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return result.stdout.strip()


def latest_tag() -> str | None:
    """The highest v* tag by version order, or None before the first release."""
    tags = run_git("tag", "--list", "v*", "--sort=-v:refname").splitlines()
    return tags[0] if tags else None


def commits(start: str | None, end: str) -> list[tuple[str, str]]:
    """(sha, subject) pairs on the first-parent line, oldest first. No start means the whole history."""
    rng = f"{start}..{end}" if start else end
    out = run_git("log", "--first-parent", "--reverse", "--pretty=format:%H%x1f%s", rng)
    return [tuple(line.split("\x1f", 1)) for line in out.splitlines() if "\x1f" in line]  # type: ignore[misc]


def repo_url(remote: str = "origin") -> str:
    """The https URL of a remote, from either its ssh or https form. Empty when there is none."""
    try:
        url = run_git("remote", "get-url", remote)
    except RuntimeError:
        return ""
    if m := re.match(r"^git@([^:]+):(.+)$", url):
        url = f"https://{m.group(1)}/{m.group(2)}"
    return url.removesuffix(".git") if url.startswith("http") else ""


def render(entries: list[Entry], base_url: str = "") -> str:
    """Markdown grouped as a Breaking changes section first, then each category in display order."""
    by_cat: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        by_cat[e.category].append(e)
    breaking = [e for e in entries if e.breaking]

    def link(label: str, path: str) -> str:
        return f"[{label}]({base_url}/{path})" if base_url else label

    def line(e: Entry) -> str:
        scope = f"**{e.scope}**: " if e.scope else ""
        refs = []
        if e.pr is not None:
            refs.append(link(f"#{e.pr}", f"pull/{e.pr}"))
        elif e.sha:
            refs.append(link(e.sha[:7], f"commit/{e.sha}"))
        refs += [f"issue {link(f'#{n}', f'issues/{n}')}" for n in e.issues]
        return f"- {scope}{e.message} ({', '.join(refs)})" if refs else f"- {scope}{e.message}"

    def section(title: str, items: list[Entry]) -> list[str]:
        plural = "s" if len(items) != 1 else ""
        return [f"## {title} ({len(items)} change{plural})", "", *map(line, items), ""]

    out: list[str] = []
    if breaking:
        out += section("Breaking changes", breaking)
    for key, title in CATEGORIES.items():
        if by_cat.get(key):
            out += section(title, by_cat[key])
    return "\n".join(out).rstrip() + "\n"


def build(start: str | None, end: str, base_url: str) -> str:
    return render([parse_subject(s, sha) for sha, s in commits(start, end)], base_url)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Release notes from git history.")
    p.add_argument(
        "--start", help="exclusive start ref (default: the highest v* tag, else all history)"
    )
    p.add_argument("--end", default="HEAD", help="inclusive end ref (default: HEAD)")
    p.add_argument(
        "--next-version",
        action="store_true",
        help="print the next vX.Y.Z from the subjects since --start, and exit 3 when none is release-worthy",
    )
    p.add_argument("--output", help="write to this file instead of stdout")
    p.add_argument("--repo-url", help="base URL for links (default: from the origin remote)")
    args = p.parse_args(argv)

    start = args.start or latest_tag()
    if start is None:
        print("no v* tag found: listing the whole history", file=sys.stderr)
    if args.next_version:
        entries = [parse_subject(s, sha) for sha, s in commits(start, args.end)]
        nxt = next_version(parse_version_tag(start), entries)
        if nxt is None:
            print("no feat, fix, perf or breaking change since the last tag", file=sys.stderr)
            return 3
        print("v{}.{}.{}".format(*nxt))
        return 0
    base = args.repo_url if args.repo_url is not None else repo_url()
    notes = build(start, args.end, base)
    if args.output:
        with open(args.output, "w") as f:
            f.write(notes)
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

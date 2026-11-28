"""Release notes from git history, for the squash-merge subjects this repo's conventions produce.

A subject reads `type(context)!: [#N] message (#PR)`, or `[no-issue]` in place of the issue.
Notes are written to stdout or a file and are never committed: they live in the GitHub Release body,
and a markdown copy is regenerated from git whenever one is needed.

    python3 python/changelog.py                      # last v* tag to HEAD, or the whole history
    python3 python/changelog.py --start v0.1.0 --end v0.2.0
    python3 python/changelog.py --links gitlab       # a copy for readers who only have GitLab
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


def to_https(url: str) -> str:
    """The https form of a remote URL (ssh or https), or an empty string for anything else."""
    if m := re.match(r"^git@([^:]+):(.+)$", url):
        url = f"https://{m.group(1)}/{m.group(2)}"
    return url.removesuffix(".git") if url.startswith("http") else ""


def repo_url(links: str = "github") -> str:
    """The https URL the links point at: `origin` for github, the first gitlab remote for gitlab."""
    try:
        if links == "github":
            return to_https(run_git("remote", "get-url", "origin"))
        for name in run_git("remote").splitlines():
            url = to_https(run_git("remote", "get-url", name))
            if url and "gitlab" in url.split("/")[2]:
                return url
    except RuntimeError:
        pass
    return ""


def render(entries: list[Entry], base_url: str = "", links: str = "github") -> str:
    """Markdown grouped as a Breaking changes section first, then each category in display order.

    links="github" links PRs and issues, which live on GitHub, and falls back to the commit for a
    change with no PR. links="gitlab" links only the commit, which exists on both forges, and
    leaves PR and issue numbers as plain text because a reader there may not reach GitHub.
    """
    by_cat: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        by_cat[e.category].append(e)
    breaking = [e for e in entries if e.breaking]

    def link(label: str, path: str) -> str:
        return f"[{label}]({base_url}/{path})" if base_url else label

    def commit_ref(sha: str) -> str:
        return link(sha[:7], f"-/commit/{sha}" if links == "gitlab" else f"commit/{sha}")

    def line(e: Entry) -> str:
        scope = f"**{e.scope}**: " if e.scope else ""
        refs = []
        if links == "gitlab":
            if e.sha:
                refs.append(commit_ref(e.sha))
            if e.pr is not None:
                refs.append(f"#{e.pr}")
            refs += [f"issue #{n}" for n in e.issues]
        else:
            if e.pr is not None:
                refs.append(link(f"#{e.pr}", f"pull/{e.pr}"))
            elif e.sha:
                refs.append(commit_ref(e.sha))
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


def build(start: str | None, end: str, base_url: str, links: str = "github") -> str:
    return render([parse_subject(s, sha) for sha, s in commits(start, end)], base_url, links)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Release notes from git history.")
    p.add_argument(
        "--start", help="exclusive start ref (default: the highest v* tag, else all history)"
    )
    p.add_argument("--end", default="HEAD", help="inclusive end ref (default: HEAD)")
    p.add_argument("--output", help="write to this file instead of stdout")
    p.add_argument(
        "--links",
        choices=["github", "gitlab"],
        default="github",
        help="github: link PRs and issues (default). gitlab: link commits only, refs as plain text",
    )
    p.add_argument(
        "--repo-url", help="base URL for links (default: the origin or first gitlab remote)"
    )
    args = p.parse_args(argv)

    start = args.start or latest_tag()
    if start is None:
        print("no v* tag found: listing the whole history", file=sys.stderr)
    base = args.repo_url if args.repo_url is not None else repo_url(args.links)
    notes = build(start, args.end, base, args.links)
    if args.output:
        with open(args.output, "w") as f:
            f.write(notes)
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

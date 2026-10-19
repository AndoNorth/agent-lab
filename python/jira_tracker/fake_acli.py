"""A stand-in for `acli` in the mock profile: the read commands over the mock JIRA, and nothing else.

It prints what acli prints with --json (a work item, or a list of them), read from the mock service's JIRA
REST routes, so a run needs no account and no network. It has no write command to be called by mistake, and
it refuses anything the real runner's allowlist refuses.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

from jira_tracker.acli import ReadOnlyViolation, check_read_only


def _get(url: str) -> object:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            raise SystemExit(
                "Error: the work item does not exist or you do not have permission (404)"
            ) from err
        raise SystemExit(f"Error: the mock JIRA answered {err.code}") from err
    except OSError as err:
        raise SystemExit(f"Error: cannot reach the mock JIRA: {err}") from err


def main(argv: list[str]) -> None:
    try:
        check_read_only(tuple(argv))
    except ReadOnlyViolation as err:
        raise SystemExit(f"fake acli: {err}") from err
    base = os.environ.get("AIATM_FAKE_ACLI_JIRA_URL", "http://mock-apis:8000/jira").rstrip("/")
    if argv[:3] == ["jira", "workitem", "view"]:
        print(json.dumps(_get(f"{base}/rest/api/3/issue/{urllib.parse.quote(argv[3])}")))
        return
    flags: dict[str, str] = {}
    rest = iter(argv[3:])
    for flag in rest:
        if flag != "--json":
            flags[flag] = next(rest)
    query = urllib.parse.urlencode(
        {"jql": flags.get("--jql", ""), "maxResults": flags.get("--limit", "50")}
    )
    print(json.dumps(_get(f"{base}/rest/api/3/search?{query}")["issues"]))  # type: ignore[index]


if __name__ == "__main__":
    main(sys.argv[1:])

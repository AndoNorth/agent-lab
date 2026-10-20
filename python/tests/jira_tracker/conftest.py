import json
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jira_tracker.acli import AcliError, AcliRunner
from jira_tracker.scope import Scope
from jira_tracker.tracker import JiraTracker
from local_backend.app import create_app

KEY = {"X-Integration-Key": "test-key"}
BASE_JQL = "project in (STX, DOC)"


def scope(**kw) -> Scope:
    return Scope(**{"base_jql": BASE_JQL, **kw})


def adf(text: str) -> dict:
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


def issue(key: str, labels: list[str], **fields) -> dict:
    return {
        "key": key,
        "fields": {
            "summary": f"Title of {key}",
            "description": adf(f"Body of {key}"),
            "labels": labels,
            "issuetype": {"name": "Story"},
            "priority": {"name": "High"},
            "project": {"key": key.split("-")[0]},
            **fields,
        },
    }


ISSUES = {
    "STX-1": issue("STX-1", ["aiatm-sandbox", "backend"]),
    "STX-2": issue("STX-2", ["backend"]),
    "STX-3": issue("STX-3", ["aiatm-sandbox"]),
}


class StubAcli:
    """Answers the two read commands from a dict and records every call, so a test sees what reached acli."""

    def __init__(self, issues: dict[str, dict] | None = None) -> None:
        self.issues = ISSUES if issues is None else issues
        self.calls: list[tuple[str, ...]] = []
        self.error: AcliError | None = None
        self.search_output: object | None = None

    def run(self, *argv: str) -> str:
        self.calls.append(argv)
        if self.error:
            raise self.error
        if argv[:3] == ("jira", "workitem", "view"):
            found = self.issues.get(argv[3])
            if found is None:
                raise AcliError("not_found", "work item does not exist (404)")
            return json.dumps(found)
        payload = (
            self.search_output if self.search_output is not None else list(self.issues.values())
        )
        return json.dumps(payload)


@pytest.fixture
def acli() -> StubAcli:
    return StubAcli()


@pytest.fixture
def tracker(acli) -> JiraTracker:
    return JiraTracker(
        acli,  # type: ignore[arg-type]
        scope(site_url="https://example.atlassian.net", acceptance_field="customfield_10100"),
    )


@pytest.fixture
def client(tracker) -> TestClient:
    return TestClient(create_app(tracker, None, key=KEY["X-Integration-Key"]), headers=KEY)


def fake_binary(tmp_path: Path, body: str) -> str:
    """An executable that stands in for acli and logs its arguments to `calls.log` beside it."""
    script = tmp_path / "acli"
    script.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/calls.log"\n{body}\n')
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


def runner(binary: str, **kw) -> AcliRunner:
    return AcliRunner(binary, **kw)

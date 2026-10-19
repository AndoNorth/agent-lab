import os
from pathlib import Path

from fastapi import FastAPI

from jira_tracker.acli import AcliRunner
from jira_tracker.tracker import JiraTracker
from local_backend.app import create_app


def from_env() -> FastAPI:
    """The four tracker operations over acli. It answers the same contract and error shape as local-backend, so
    it is one more base URL to the worker and the api-* workflows, and it holds the only copy of the acli login."""
    home = Path(os.environ.get("AIATM_ACLI_HOME", "/acli-home"))
    login = os.environ.get("AIATM_ACLI_LOGIN_DIR")
    acli = AcliRunner(
        os.environ.get("AIATM_ACLI_BIN", "acli"),
        login_dir=Path(login) if login else None,
        home=home if login else None,
        timeout_s=float(os.environ.get("AIATM_ACLI_TIMEOUT_S", "25")),
    )
    tracker = JiraTracker(
        acli,
        base_jql=os.environ.get("AIATM_JIRA_BASE_JQL", ""),
        label=os.environ.get("AIATM_JIRA_SANDBOX_LABEL") or "aiatm-sandbox",
        site_url=os.environ.get("AIATM_JIRA_SITE_URL") or None,
        acceptance_field=os.environ.get("AIATM_JIRA_ACCEPTANCE_FIELD") or None,
    )
    return create_app(tracker, None, os.environ.get("AIATM_INTEGRATION_KEY", ""))

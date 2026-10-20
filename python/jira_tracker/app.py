import logging
import os
from pathlib import Path

from fastapi import FastAPI

from jira_tracker import scope as scope_file
from jira_tracker.acli import AcliRunner
from jira_tracker.tracker import JiraTracker
from local_backend.app import create_app


def from_env() -> FastAPI:
    """The four tracker operations over acli. It answers the same contract and error shape as local-backend, so
    it is one more base URL to the worker and the api-* workflows, and it holds the only copy of the acli login."""
    scope = scope_file.load()
    if scope.demo_no_label:
        logging.getLogger("uvicorn.error").warning(
            "DEMO ONLY: AIATM_JIRA_DEMO_NO_LABEL waives the opt-in label, so every ticket of the scope is in play. "
            "Real runs always filter by label, and the live profile refuses this setting."
        )
    acli = None
    if not scope.replay:
        home = Path(os.environ.get("AIATM_ACLI_HOME", "/acli-home"))
        login = os.environ.get("AIATM_ACLI_LOGIN_DIR")
        acli = AcliRunner(
            os.environ.get("AIATM_ACLI_BIN", "acli"),
            login_dir=Path(login) if login else None,
            home=home if login else None,
            timeout_s=float(os.environ.get("AIATM_ACLI_TIMEOUT_S", "25")),
        )
    return create_app(JiraTracker(acli, scope), None, os.environ.get("AIATM_INTEGRATION_KEY", ""))

import os

from fastapi import FastAPI

from mock_apis import admin, github, gitlab, jira, llm
from mock_apis.chaos import Chaos
from mock_apis.db import Database


def create_app(db_path: str | None = None) -> FastAPI:
    app = FastAPI(title="mock-apis")
    db = Database(db_path or os.environ.get("AIATM_MOCK_DB_PATH", "mock.db"))
    db.init()
    app.state.db = db
    app.state.llm = llm.LlmState()
    app.state.chaos = Chaos()
    app.state.gitlab_protected = {}
    app.include_router(jira.router)
    app.include_router(github.router)
    app.include_router(github.admin_router)
    app.include_router(gitlab.router)
    app.include_router(gitlab.admin_router)
    app.include_router(llm.router)
    app.include_router(admin.router)
    app.include_router(llm.admin_router)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app

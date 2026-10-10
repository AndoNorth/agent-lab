import os

from fastapi import FastAPI

from mock_apis import admin, jira
from mock_apis.db import Database


def create_app(db_path: str | None = None) -> FastAPI:
    app = FastAPI(title="mock-apis")
    db = Database(db_path or os.environ.get("MOCK_DB_PATH", "mock.db"))
    db.init()
    app.state.db = db
    app.include_router(jira.router)
    app.include_router(admin.router)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app

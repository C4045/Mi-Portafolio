"""Local UI and an operator-launched, fixed-scope deterministic workflow."""

import secrets
import time
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from domain import Call, Execution, digest


def register_ui(app, store, human, dispatch):
    def workflow_agent(db, workspace):
        id = "workflow-" + digest(workspace)[:24]
        principal = db.execute(
            "SELECT * FROM principals WHERE id=? AND workspace=?", (id, workspace)
        ).fetchone()
        if not principal:
            db.execute(
                "INSERT INTO principals VALUES(?,?,?,?)",
                (digest(secrets.token_urlsafe(32)), id, workspace, "agent"),
            )
            principal = db.execute(
                "SELECT * FROM principals WHERE id=? AND workspace=?", (id, workspace)
            ).fetchone()
        return dict(principal)

    @app.get("/identity")
    def identity(p: Annotated[dict, Depends(human)]):
        return {key: p[key] for key in ["id", "workspace", "role"]}

    @app.post("/workflows", status_code=201)
    def start(body: Execution, p: Annotated[dict, Depends(human)]):
        with store.transaction() as db:
            agent = workflow_agent(db, p["workspace"])
            count = db.execute(
                "SELECT COUNT(*) FROM executions WHERE workspace=? AND agent=? AND created>?",
                (p["workspace"], agent["id"], time.time() - 60),
            ).fetchone()[0]
            if count >= 10:
                raise HTTPException(429, "Workflow creation limit reached")
            return {"id": store.execution(db, agent, body.label), "mode": "deterministic"}

    @app.post("/workflows/{id}/steps/{step}")
    def step(id: str, step: int, p: Annotated[dict, Depends(human)]):
        tools = ["customer.read", "report.create", "mail.prepare", "resource.delete"]
        if step not in range(len(tools)):
            raise HTTPException(404, "Workflow step not found")
        with store.transaction() as db:
            agent = workflow_agent(db, p["workspace"])
            run = db.execute(
                "SELECT id FROM executions WHERE id=? AND workspace=? AND agent=?",
                (id, p["workspace"], agent["id"]),
            ).fetchone()
            if not run:
                raise HTTPException(404, "Workflow not found")
            # Prevent skipping/reordering; retrying an already-created step remains idempotent.
            for prior in range(step):
                if not db.execute(
                    "SELECT id FROM calls WHERE execution_id=? AND key=? AND workspace=?",
                    (id, f"{id}-{prior}", p["workspace"]),
                ).fetchone():
                    raise HTTPException(409, "Previous workflow step has not been observed")
        return dispatch(
            Call(key=f"{id}-{step}", tool=tools[step], resource="customer-001", execution_id=id), agent
        )

    @app.middleware("http")
    async def ui_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            (
                "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                "font-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
            )
            if request.url.path.startswith("/app")
            else response.headers.get("Content-Security-Policy", "frame-ancestors 'none'")
        )
        return response

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/app/")

    app.mount("/app", StaticFiles(directory=Path(__file__).parent / "web", html=True), name="ui")

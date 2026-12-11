"""Authenticated AEGIS gateway and human control API."""

from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException

from authentication import authenticate
from domain import (
    ENGINE_VERSION,
    Call,
    Execution,
    Policy,
    canonical,
    digest,
)
from gateway import call_view, create_execution, resolve_call, submit_call
from history import register_history_routes
from laboratory import register_laboratory
from mcp_adapter import build_mcp
from storage import Store
from ui import register_ui


def create_app(root="var"):
    store = Store(root)
    mcp_server, mcp_app, mcp_info = build_mcp(store)

    @asynccontextmanager
    async def lifespan(app):
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(title="AEGIS — Agent Security Gateway", version="0.3.0", lifespan=lifespan)
    app.state.store = store

    def identity(authorization: str = Header(default="")):
        return authenticate(store, authorization)

    def human(p: Annotated[dict, Depends(identity)]):
        if p["role"] != "human":
            raise HTTPException(403, "Human role required")
        return p

    @app.get("/health")
    def health():
        with store.transaction(write=False) as db:
            db.execute("SELECT 1")
        return {"status": "ok"}

    @app.post("/executions", status_code=201)
    def execution(body: Execution, p: Annotated[dict, Depends(identity)]):
        return create_execution(store, body, p)

    @app.post("/calls", status_code=201)
    def call(body: Call, p: Annotated[dict, Depends(identity)]):
        return submit_call(store, body, p)

    view = call_view

    @app.get("/calls")
    def calls(p: Annotated[dict, Depends(human)]):
        with store.transaction(write=False) as db:
            return [
                view(r)
                for r in db.execute(
                    "SELECT * FROM calls WHERE workspace=? ORDER BY created DESC LIMIT 100", (p["workspace"],)
                )
            ]

    @app.post("/calls/{id}/{action}")
    def resolve(id: str, action: Literal["approve", "reject", "cancel"], p: Annotated[dict, Depends(human)]):
        return resolve_call(store, id, action, p)

    @app.get("/calls/{id}")
    def inspect_call(id: str, p: Annotated[dict, Depends(human)]):
        with store.transaction(write=False) as db:
            row = db.execute(
                "SELECT * FROM calls WHERE id=? AND workspace=?", (id, p["workspace"])
            ).fetchone()
            if not row:
                raise HTTPException(404, "Call not found")
            return view(row)

    @app.post("/policies", status_code=201)
    def policy(body: Policy, p: Annotated[dict, Depends(human)]):
        with store.transaction() as db:
            version = db.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM policies WHERE workspace=?", (p["workspace"],)
            ).fetchone()[0]
            db.execute(
                "INSERT INTO policies VALUES(?,?,?)", (p["workspace"], version, canonical(body.model_dump()))
            )
            store.event(
                db,
                p["workspace"],
                {
                    "type": "policy.created",
                    "version": version,
                    "digest": digest(canonical(body.model_dump())),
                    "engine_version": ENGINE_VERSION,
                },
            )
            return {"version": version}

    @app.get("/evidence")
    def evidence(p: Annotated[dict, Depends(human)]):
        return store.evidence(p["workspace"])

    register_history_routes(app, store, human)
    register_ui(app, store, human, call)
    register_laboratory(app, store, human)

    @app.get("/integrations/mcp")
    def integration(p: Annotated[dict, Depends(human)]):
        return mcp_info

    app.mount("/mcp", mcp_app, name="mcp")
    return app

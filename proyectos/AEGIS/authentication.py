"""Existing local bearer identities shared by REST and the MCP boundary."""

from fastapi import HTTPException

from domain import digest


def authenticate(store, authorization):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    with store.transaction(write=False) as db:
        principal = db.execute(
            "SELECT * FROM principals WHERE token=?", (digest(authorization[7:]),)
        ).fetchone()
    if not principal:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    return {key: principal[key] for key in ["id", "workspace", "role"]}

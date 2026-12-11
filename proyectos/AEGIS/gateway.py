"""Shared gateway services used by HTTP, workflows and isolated defensive experiments."""

import json
import secrets
import time

from fastapi import HTTPException

from domain import authorize, canonical, request_commitment, rpc_commitment, valid_arguments


def call_view(row):
    return {
        k: row[k]
        for k in [
            "id",
            "tool",
            "resource",
            "version",
            "decision",
            "rule",
            "state",
            "fingerprint",
            "expires",
            "execution_id",
        ]
    } | {"result": json.loads(row["result"]) if row["result"] else None}


def create_execution(store, body, p):
    if p["role"] != "agent":
        raise HTTPException(403, "Agent identity required")
    with store.transaction() as db:
        count = db.execute(
            "SELECT COUNT(*) FROM executions WHERE workspace=? AND agent=? AND created>?",
            (p["workspace"], p["id"], time.time() - 60),
        ).fetchone()[0]
        if count >= 30:
            raise HTTPException(429, "Execution creation limit reached")
        return {"id": store.execution(db, p, body.label)}


def submit_call(store, body, p, *, transport="rest", protocol_version=None, rpc_id=None):
    if p["role"] != "agent":
        raise HTTPException(403, "Agent identity required")
    if not valid_arguments(body.tool, body.arguments):
        raise HTTPException(422, "Invalid tool arguments; no operation executed")
    fingerprint = request_commitment(store.key, body.tool, body.resource, body.arguments)
    with store.transaction() as db:
        old = db.execute(
            "SELECT * FROM calls WHERE workspace=? AND agent=? AND key=?",
            (p["workspace"], p["id"], body.key),
        ).fetchone()
        if old:
            if old["fingerprint"] != fingerprint or (
                body.execution_id and old["execution_id"] != body.execution_id
            ):
                raise HTTPException(409, "Idempotency key bound to other arguments")
            return call_view(old)
        count = db.execute(
            "SELECT COUNT(*) FROM calls WHERE workspace=? AND agent=? AND created>?",
            (p["workspace"], p["id"], time.time() - 60),
        ).fetchone()[0]
        if count >= 30:
            raise HTTPException(429, "Agent request limit reached")
        policy = db.execute(
            "SELECT * FROM policies WHERE workspace=? ORDER BY version DESC LIMIT 1", (p["workspace"],)
        ).fetchone()
        assessment = authorize(json.loads(policy["body"]), body.tool, body.resource)
        decision, rule = assessment["decision"], assessment["rule"]
        execution_id = body.execution_id
        if execution_id:
            run = db.execute(
                "SELECT id FROM executions WHERE id=? AND workspace=? AND agent=?",
                (execution_id, p["workspace"], p["id"]),
            ).fetchone()
            if not run:
                raise HTTPException(404, "Execution not found")
            if (
                db.execute("SELECT COUNT(*) FROM calls WHERE execution_id=?", (execution_id,)).fetchone()[0]
                >= 200
            ):
                raise HTTPException(409, "Execution operation limit reached")
        else:
            execution_id = store.execution(db, p, "Single operation")
        id, now = secrets.token_hex(16), time.time()
        state = (
            "denied" if decision == "DENY" else "waiting" if decision == "REQUIRE_APPROVAL" else "authorized"
        )
        db.execute(
            "INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                id,
                p["workspace"],
                p["id"],
                body.key,
                fingerprint,
                body.tool,
                body.resource,
                canonical(body.arguments),
                policy["version"],
                decision,
                rule,
                state,
                now,
                now + 300,
                None,
                execution_id,
            ),
        )
        store.event(
            db,
            p["workspace"],
            {
                "type": "policy.decided",
                "call_id": id,
                "agent": p["id"],
                "tool": body.tool,
                "resource": body.resource,
                "arguments_digest": fingerprint,
                "decision": decision,
                "rule": rule,
                "policy_version": policy["version"],
                **assessment,
                "transport": transport,
                **(
                    {
                        "mcp_protocol_version": protocol_version,
                        "rpc_id_digest": rpc_commitment(store.key, rpc_id),
                    }
                    if transport == "mcp"
                    else {}
                ),
            },
        )
        row = db.execute("SELECT * FROM calls WHERE id=?", (id,)).fetchone()
        if state == "authorized":
            store.execute_guarded(db, row)
        return call_view(db.execute("SELECT * FROM calls WHERE id=?", (id,)).fetchone())


def resolve_call(store, id, action, p):
    if p["role"] != "human":
        raise HTTPException(403, "Human role required")
    if action not in {"approve", "reject", "cancel"}:
        raise HTTPException(422, "Unknown approval action")
    with store.transaction() as db:
        row = db.execute("SELECT * FROM calls WHERE id=? AND workspace=?", (id, p["workspace"])).fetchone()
        if not row:
            raise HTTPException(404, "Call not found")
        if row["state"] != "waiting":
            raise HTTPException(409, "Approval already resolved")
        state = (
            "expired"
            if row["expires"] <= time.time()
            else {"approve": "authorized", "reject": "rejected", "cancel": "cancelled"}[action]
        )
        current_policy = None
        assessment = None
        if state == "authorized":
            current_policy = db.execute(
                "SELECT * FROM policies WHERE workspace=? ORDER BY version DESC LIMIT 1",
                (p["workspace"],),
            ).fetchone()
            assessment = authorize(json.loads(current_policy["body"]), row["tool"], row["resource"])
            if assessment["decision"] == "DENY":
                state = "revoked"
        db.execute("UPDATE calls SET state=? WHERE id=?", (state, id))
        store.event(
            db,
            p["workspace"],
            {
                "type": "approval." + state,
                "call_id": id,
                "human": p["id"],
                "fingerprint": row["fingerprint"],
                **(
                    {"checked_policy_version": current_policy["version"], "assessment": assessment}
                    if current_policy is not None
                    else {}
                ),
            },
        )
        if state == "authorized":
            store.execute_guarded(db, row)
        return call_view(db.execute("SELECT * FROM calls WHERE id=?", (id,)).fetchone())

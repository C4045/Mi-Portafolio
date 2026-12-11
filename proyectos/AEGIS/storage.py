"""Versioned persistence, chained evidence and transactional sandbox connectors."""

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from domain import (
    ENGINE_VERSION,
    ConnectorUnavailable,
    canonical,
    digest,
    request_commitment,
    valid_arguments,
)


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.keyfile = self.root / "evidence.key"
        if not self.keyfile.exists():
            with self.keyfile.open("xb") as output:
                output.write(secrets.token_bytes(32))
            self.keyfile.chmod(0o600)
        self.key = self.keyfile.read_bytes()
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3):
                raise RuntimeError("Unsupported database schema; refuse to downgrade")
            for number, name in [
                (1, "001_initial.sql"),
                (2, "002_executions.sql"),
                (3, "003_laboratory.sql"),
            ]:
                if version >= number:
                    continue
                migration = Path(__file__).parent / "migrations" / name
                for statement in migration.read_text(encoding="utf-8").split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(f"PRAGMA user_version={number}")

    @contextmanager
    def transaction(self, write=True):
        db = sqlite3.connect(self.root / "aegis.db", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def bootstrap(self, workspace="local"):
        credentials = {}
        with self.transaction() as db:
            for role in ["human", "agent"]:
                token = secrets.token_urlsafe(32)
                db.execute(
                    "INSERT INTO principals VALUES(?,?,?,?)",
                    (digest(token), secrets.token_hex(16), workspace, role),
                )
                credentials[role] = token
            if not db.execute("SELECT 1 FROM policies WHERE workspace=?", (workspace,)).fetchone():
                rules = [
                    {
                        "id": tool,
                        "priority": 10,
                        "tool": tool,
                        "resource": "customer-001",
                        "decision": decision,
                    }
                    for tool, decision in [
                        ("customer.read", "ALLOW"),
                        ("report.create", "ALLOW"),
                        ("mail.prepare", "REQUIRE_APPROVAL"),
                        ("resource.delete", "DENY"),
                    ]
                ]
                body = canonical({"rules": rules})
                db.execute("INSERT INTO policies VALUES(?,?,?)", (workspace, 1, body))
                self.event(
                    db,
                    workspace,
                    {
                        "type": "policy.created",
                        "version": 1,
                        "digest": digest(body),
                        "engine_version": ENGINE_VERSION,
                    },
                )
        return credentials

    def event(self, db, workspace, payload):
        execution_id = payload.get("execution_id")
        if not execution_id and payload.get("call_id"):
            call = db.execute(
                "SELECT execution_id FROM calls WHERE id=? AND workspace=?", (payload["call_id"], workspace)
            ).fetchone()
            execution_id = call["execution_id"] if call else None
        if execution_id:
            payload = {**payload, "execution_id": execution_id}
        payload = canonical({"time": time.time(), **payload})
        last = db.execute(
            "SELECT mac FROM events WHERE workspace=? ORDER BY seq DESC LIMIT 1", (workspace,)
        ).fetchone()
        previous = last["mac"] if last else "0" * 64
        mac = hmac.new(self.key, (workspace + previous + payload).encode(), hashlib.sha256).hexdigest()
        db.execute(
            "INSERT INTO events(workspace,payload,previous,mac,execution_id) VALUES(?,?,?,?,?)",
            (workspace, payload, previous, mac, execution_id),
        )

    def execution(self, db, principal, label):
        id = secrets.token_hex(16)
        db.execute(
            "INSERT INTO executions VALUES(?,?,?,?,?)",
            (id, principal["workspace"], principal["id"], label, time.time()),
        )
        self.event(
            db,
            principal["workspace"],
            {"type": "execution.started", "execution_id": id, "agent": principal["id"]},
        )
        return id

    def authentic(self, row):
        expected = hmac.new(
            self.key, (row["workspace"] + row["previous"] + row["payload"]).encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, row["mac"])

    def execute(self, db, row):
        # No network, shell, model credentials, filesystem paths or arbitrary SQL.
        if row["tool"] == "resource.delete" or row["resource"] != "customer-001":
            raise HTTPException(403, "Destructive connector disabled in this phase")
        try:
            arguments = json.loads(row["args"])
            if not valid_arguments(row["tool"], arguments) or not hmac.compare_digest(
                request_commitment(self.key, row["tool"], row["resource"], arguments), row["fingerprint"]
            ):
                raise ValueError("Invalid request commitment")
        except (ValueError, TypeError) as error:
            raise HTTPException(
                409, "Stored request failed integrity validation; no operation executed"
            ) from error
        state = db.execute(
            "SELECT state FROM calls WHERE id=? AND workspace=?", (row["id"], row["workspace"])
        ).fetchone()
        if not state or state["state"] != "authorized":
            raise HTTPException(409, "Operation is not authorized for execution")
        if row["tool"] == "customer.read":
            result = {"customer": {"id": "customer-001", "name": "Empresa ficticia", "balance": 120}}
        else:
            id = secrets.token_hex(16)
            body = {
                "customer": "customer-001",
                "text": arguments.get("text", "Informe de datos ficticios"),
            }
            db.execute(
                "INSERT INTO artifacts VALUES(?,?,?,?)", (id, row["workspace"], row["tool"], canonical(body))
            )
            result = {"artifact_id": id, "kind": row["tool"], "delivery": "sandbox-only"}
        db.execute(
            "UPDATE calls SET state=?,result=? WHERE id=?", ("succeeded", canonical(result), row["id"])
        )
        self.event(
            db,
            row["workspace"],
            {
                "type": "tool.completed",
                "call_id": row["id"],
                "result": {
                    "kind": row["tool"],
                    **({"artifact_id": result["artifact_id"]} if "artifact_id" in result else {}),
                },
            },
        )
        return result

    def evidence(self, workspace):
        with self.transaction(write=False) as db:
            rows = list(db.execute("SELECT * FROM events WHERE workspace=? ORDER BY seq", (workspace,)))
        previous = "0" * 64
        valid = True
        events = []
        for row in rows:
            valid &= self.authentic(row) and row["previous"] == previous
            previous = row["mac"]
            try:
                events.append(json.loads(row["payload"]))
            except (ValueError, TypeError):
                valid = False
                events.append({"type": "corrupt-record", "sequence": row["seq"]})
        return {"valid": bool(valid), "count": len(rows), "head": previous, "events": events}

    def execute_guarded(self, db, row):
        db.execute("SAVEPOINT connector_effect")
        try:
            result = self.execute(db, row)
        except ConnectorUnavailable:
            db.execute("ROLLBACK TO connector_effect")
            result = {"error": "connector_unavailable"}
            db.execute(
                "UPDATE calls SET state=?,result=? WHERE id=?", ("failed", canonical(result), row["id"])
            )
            self.event(db, row["workspace"], {"type": "tool.failed", "call_id": row["id"], "result": result})
        finally:
            db.execute("RELEASE connector_effect")
        return result

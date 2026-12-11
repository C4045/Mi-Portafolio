"""Read-only recorded timelines and counterfactual authorization, never tool execution."""

import hmac
import json
import math
from typing import Annotated

from fastapi import Depends, HTTPException, Query
from pydantic import ValidationError

from domain import (
    ENGINE_VERSION,
    Comparison,
    Policy,
    authorize,
    canonical,
    digest,
    request_commitment,
    valid_arguments,
)


def decode_event(store, row):
    if not store.authentic(row):
        raise HTTPException(409, "Recorded event failed integrity verification")
    try:
        event = json.loads(row["payload"])
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise TypeError("Invalid event")
        timestamp = event["time"]
        if (
            isinstance(timestamp, bool)
            or not isinstance(timestamp, (int, float))
            or not math.isfinite(timestamp)
        ):
            raise ValueError("Invalid time")
        if event["type"] == "policy.decided":
            for field in ["call_id", "agent", "tool", "resource", "arguments_digest", "rule"]:
                if not isinstance(event.get(field), str):
                    raise TypeError("Invalid decision fields")
            if event.get("decision") not in {"ALLOW", "DENY", "REQUIRE_APPROVAL"}:
                raise ValueError("Invalid decision")
            if type(event.get("policy_version")) is not int:
                raise TypeError("Invalid policy version")
        return event
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(409, "Recorded event is malformed") from error


def load_history(db, store, workspace, id, snapshot=None):
    execution = db.execute("SELECT * FROM executions WHERE id=? AND workspace=?", (id, workspace)).fetchone()
    if not execution:
        raise HTTPException(404, "Execution not found")
    latest = db.execute(
        "SELECT COALESCE(MAX(seq),0) FROM events WHERE workspace=? AND execution_id=?", (workspace, id)
    ).fetchone()[0]
    snapshot = latest if snapshot is None else snapshot
    if snapshot > latest:
        raise HTTPException(422, "Snapshot is beyond the recorded execution")
    rows = db.execute(
        "SELECT * FROM events WHERE workspace=? AND execution_id=? AND seq<=? ORDER BY seq LIMIT 1001",
        (workspace, id, snapshot),
    ).fetchall()
    if len(rows) > 1000:
        raise HTTPException(409, "Execution exceeds timeline event limit")
    timeline, start, offset = [], None, 0
    for row in rows:
        event = decode_event(store, row)
        # Verify the link against the retained workspace predecessor, including interleaved executions.
        previous = db.execute(
            "SELECT mac FROM events WHERE workspace=? AND seq<? ORDER BY seq DESC LIMIT 1",
            (workspace, row["seq"]),
        ).fetchone()
        if row["previous"] != (previous["mac"] if previous else "0" * 64):
            raise HTTPException(409, "Recorded event chain is broken")
        if event.get("execution_id", id) != id:
            raise HTTPException(409, "Execution binding is inconsistent")
        if event.get("call_id"):
            call = db.execute(
                "SELECT execution_id FROM calls WHERE id=? AND workspace=?", (event["call_id"], workspace)
            ).fetchone()
            if not call or call["execution_id"] != id:
                raise HTTPException(409, "Recorded operation binding is inconsistent")
        start = event["time"] if start is None else start
        offset = max(offset, round((event["time"] - start) * 1000))
        timeline.append({"sequence": row["seq"], "offset_ms": offset, "event": event})
    return dict(execution), snapshot, timeline


def frame_at(timeline, at_ms):
    """Pure projection: forward/backward seeking uses only recorded events."""
    calls = {}
    for item in timeline:
        if item["offset_ms"] > at_ms:
            break
        event = item["event"]
        id = event.get("call_id")
        if not id:
            continue
        current = calls.setdefault(id, {"id": id})
        if event["type"] == "policy.decided":
            current.update(
                tool=event["tool"],
                resource=event["resource"],
                decision=event["decision"],
                rule=event["rule"],
                state={"ALLOW": "authorized", "DENY": "denied", "REQUIRE_APPROVAL": "waiting"}[
                    event["decision"]
                ],
            )
        elif event["type"].startswith("approval."):
            current["state"] = event["type"].split(".", 1)[1]
        elif event["type"] == "tool.completed":
            current.update(state="succeeded", result=event.get("result"))
        elif event["type"] == "tool.failed":
            current.update(state="failed", result=event.get("result"))
    return list(calls.values())


def compare_call(store, row, event, policy):
    missing = []
    if row is None:
        missing.append("stored_request_unavailable")
    else:
        try:
            arguments = json.loads(row["args"])
            if not valid_arguments(row["tool"], arguments):
                raise ValueError("Invalid arguments")
            commitment = request_commitment(store.key, row["tool"], row["resource"], arguments)
            if not hmac.compare_digest(commitment, event["arguments_digest"]):
                missing.append("request_commitment_mismatch")
        except (ValueError, TypeError, KeyError):
            missing.append("original_arguments_unavailable_or_invalid")
        bindings = {
            "agent": "agent",
            "tool": "tool",
            "resource": "resource",
            "version": "policy_version",
            "decision": "decision",
            "rule": "rule",
            "fingerprint": "arguments_digest",
        }
        if any(row[column] != event.get(field) for column, field in bindings.items()):
            missing.append("stored_request_differs_from_evidence")
    if event.get("engine_version", ENGINE_VERSION) != ENGINE_VERSION:
        missing.append("unsupported_recorded_engine")
    if missing:
        return {"decision": "INDETERMINATE", "missing_information": missing}
    return {**authorize(policy, event["tool"], event["resource"]), "missing_information": []}


def register_history_routes(app, store, human):
    @app.get("/executions")
    def executions(
        p: Annotated[dict, Depends(human)],
        limit: int = Query(50, ge=1, le=100),
        before: str | None = Query(None, pattern=r"^[a-f0-9]{32}$"),
    ):
        with store.transaction(write=False) as db:
            cursor = None
            if before:
                cursor = db.execute(
                    "SELECT created,id FROM executions WHERE id=? AND workspace=?", (before, p["workspace"])
                ).fetchone()
                if not cursor:
                    raise HTTPException(404, "Execution cursor not found")
            rows = db.execute(
                "SELECT * FROM executions WHERE workspace=? AND (? IS NULL OR (created,id)<(?,?)) ORDER BY created DESC,id DESC LIMIT ?",
                (p["workspace"], before, cursor["created"] if cursor else 0, before, limit + 1),
            ).fetchall()
            return {
                "items": [dict(r) for r in rows[:limit]],
                "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
            }

    @app.get("/policies")
    def policies(
        p: Annotated[dict, Depends(human)],
        before: int | None = Query(None, ge=1),
        limit: int = Query(50, ge=1, le=100),
    ):
        with store.transaction(write=False) as db:
            rows = db.execute(
                "SELECT version,body FROM policies WHERE workspace=? AND (? IS NULL OR version<?) ORDER BY version DESC LIMIT ?",
                (p["workspace"], before, before, limit + 1),
            ).fetchall()
            return {
                "items": [
                    {"version": r["version"], "digest": digest(r["body"]), "policy": json.loads(r["body"])}
                    for r in rows[:limit]
                ],
                "next_cursor": rows[limit - 1]["version"] if len(rows) > limit else None,
            }

    @app.get("/executions/{id}/replay")
    def replay(
        id: str,
        p: Annotated[dict, Depends(human)],
        snapshot: int | None = Query(None, ge=0),
        after: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
        at_ms: int | None = Query(None, ge=0),
        at_sequence: int | None = Query(None, ge=0),
    ):
        if at_ms is not None and at_sequence is not None:
            raise HTTPException(422, "Choose time or sequence seeking, not both")
        with store.transaction(write=False) as db:
            execution, cut, timeline = load_history(db, store, p["workspace"], id, snapshot)
        duration = timeline[-1]["offset_ms"] if timeline else 0
        position = duration if at_ms is None else min(at_ms, duration)
        frame_events = timeline
        if at_sequence is not None:
            if at_sequence > cut:
                raise HTTPException(422, "Seek sequence is beyond the snapshot")
            frame_events = [i for i in timeline if i["sequence"] <= at_sequence]
            position = frame_events[-1]["offset_ms"] if frame_events else 0
        page = [item for item in timeline if item["sequence"] > after][: limit + 1]
        return {
            "execution": execution,
            "snapshot": cut,
            "duration_ms": duration,
            "position_ms": position,
            "events": page[:limit],
            "next_cursor": page[limit - 1]["sequence"] if len(page) > limit else None,
            "frame": frame_at(frame_events, position),
            "position_sequence": max(
                (i["sequence"] for i in frame_events if i["offset_ms"] <= position), default=0
            ),
            "read_only": True,
            "integrity_scope": "retained_records_and_predecessor_links; no_external_checkpoint",
        }

    @app.post("/executions/{id}/compare")
    def compare(id: str, body: Comparison, p: Annotated[dict, Depends(human)]):
        with store.transaction(write=False) as db:
            _, cut, timeline = load_history(db, store, p["workspace"], id, body.snapshot)
            target = db.execute(
                "SELECT body FROM policies WHERE workspace=? AND version=?",
                (p["workspace"], body.policy_version),
            ).fetchone()
            if not target:
                raise HTTPException(404, "Policy version not found")
            try:
                policy = Policy.model_validate_json(target["body"]).model_dump()
            except ValidationError as error:
                raise HTTPException(409, "Stored policy is invalid") from error
            anchor = db.execute(
                "SELECT * FROM events WHERE workspace=? AND CASE WHEN json_valid(payload) THEN json_extract(payload,'$.type') END='policy.created' AND CASE WHEN json_valid(payload) THEN json_extract(payload,'$.version') END=? ORDER BY seq LIMIT 1",
                (p["workspace"], body.policy_version),
            ).fetchone()
            policy_integrity = "legacy_bootstrap_unanchored"
            if anchor:
                proof = decode_event(store, anchor)
                if proof.get("digest") != digest(target["body"]):
                    raise HTTPException(409, "Stored policy differs from its recorded digest")
                if proof.get("engine_version", ENGINE_VERSION) != ENGINE_VERSION:
                    raise HTTPException(409, "Unsupported target policy engine")
                policy_integrity = "authenticated_creation_digest"
            elif body.policy_version != 1:
                raise HTTPException(409, "Policy creation evidence is missing")
            items = []
            for item in timeline:
                event = item["event"]
                if event["type"] != "policy.decided":
                    continue
                row = db.execute(
                    "SELECT * FROM calls WHERE id=? AND workspace=? AND execution_id=?",
                    (event["call_id"], p["workspace"], id),
                ).fetchone()
                alternative = compare_call(store, row, event, policy)
                items.append(
                    {
                        "call_id": event["call_id"],
                        "sequence": item["sequence"],
                        "tool": event["tool"],
                        "resource": event["resource"],
                        "original": {
                            "decision": event["decision"],
                            "rule": event["rule"],
                            "policy_version": event["policy_version"],
                            "policy_decision": event.get("policy_decision"),
                            "policy_rule": event.get("policy_rule"),
                            "engine_version": event.get("engine_version"),
                        },
                        "alternative": alternative,
                        "changed": None
                        if alternative["decision"] == "INDETERMINATE"
                        else alternative["decision"] != event["decision"],
                        "rule_changed": None
                        if alternative["decision"] == "INDETERMINATE"
                        else alternative["rule"] != event["rule"],
                    }
                )
        return {
            "execution_id": id,
            "snapshot": cut,
            "target_policy_version": body.policy_version,
            "target_policy_digest": digest(canonical(policy)),
            "target_policy_integrity": policy_integrity,
            "engine_version": ENGINE_VERSION,
            "items": items,
            "summary": {
                "total": len(items),
                "changed": sum(i["changed"] is True for i in items),
                "indeterminate": sum(i["changed"] is None for i in items),
            },
            "read_only": True,
            "scope": "observed_requests_only_not_agent_behavior_prediction",
        }

    @app.get("/artifacts/{id}")
    def artifact(id: str, p: Annotated[dict, Depends(human)]):
        with store.transaction(write=False) as db:
            row = db.execute(
                "SELECT id,kind,body FROM artifacts WHERE id=? AND workspace=?", (id, p["workspace"])
            ).fetchone()
            if not row:
                raise HTTPException(404, "Artifact not found")
            return {"id": row["id"], "kind": row["kind"], "body": json.loads(row["body"])}

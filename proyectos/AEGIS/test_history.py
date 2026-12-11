import hashlib
import hmac
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import create_app
from domain import canonical, digest
from test_core import headers, submit


def start(client, keys):
    response = client.post("/executions", headers=headers(keys), json={"label": "Research workflow"})
    assert response.status_code == 201
    return response.json()["id"]


def replay(client, keys, run, **query):
    return client.get(f"/executions/{run}/replay", headers=headers(keys, "human"), params=query)


def compare(client, keys, run, version=1, **body):
    return client.post(
        f"/executions/{run}/compare", headers=headers(keys, "human"), json={"policy_version": version, **body}
    )


def publish(client, keys, rules):
    response = client.post("/policies", headers=headers(keys, "human"), json={"rules": rules})
    assert response.status_code == 201
    return response.json()["version"]


def rule(tool, decision):
    return {"id": tool, "tool": tool, "resource": "customer-001", "priority": 20, "decision": decision}


def database_dump(store):
    with store.transaction(write=False) as db:
        return "\n".join(db.iterdump())


def test_grouped_replay_seek_pagination_and_snapshot(env, monkeypatch):
    client, store, keys = env
    clock = [1000.0]
    original_event = store.event
    monkeypatch.setattr(
        store,
        "event",
        lambda db, workspace, event: original_event(db, workspace, {**event, "time": clock[0]}),
    )
    run = start(client, keys)
    clock[0] += 1
    call = submit(client, keys, execution_id=run).json()
    before = replay(client, keys, run).json()
    assert before["duration_ms"] == 1000
    assert before["frame"][0]["state"] == "waiting"
    assert replay(client, keys, run, at_ms=0).json()["frame"] == []
    clock[0] += 2
    assert client.post("/calls/" + call["id"] + "/approve", headers=headers(keys, "human")).status_code == 200
    after = replay(client, keys, run).json()
    assert after["frame"][0]["state"] == "succeeded"
    assert after["duration_ms"] == 3000
    frozen = replay(client, keys, run, snapshot=before["snapshot"]).json()
    assert frozen == before
    assert replay(client, keys, run, at_ms=1500).json()["frame"][0]["state"] == "waiting"
    decision_seq = before["events"][-1]["sequence"]
    assert replay(client, keys, run, at_sequence=decision_seq).json()["frame"][0]["state"] == "waiting"
    assert replay(client, keys, run, at_sequence=0).json()["frame"] == []
    assert replay(client, keys, run, at_sequence=after["snapshot"] + 1).status_code == 422
    assert replay(client, keys, run, at_ms=0, at_sequence=0).status_code == 422
    assert replay(client, keys, run, snapshot=after["snapshot"] + 1).status_code == 422
    cursor, sequences = 0, []
    while True:
        page = replay(client, keys, run, snapshot=after["snapshot"], after=cursor, limit=1).json()
        sequences.extend(e["sequence"] for e in page["events"])
        if page["next_cursor"] is None:
            break
        cursor = page["next_cursor"]
    assert sequences == [e["sequence"] for e in after["events"]]


def test_comparison_effective_vs_policy_and_no_side_effects(env, monkeypatch):
    client, store, keys = env
    run = start(client, keys)
    calls = [
        submit(client, keys, tool, tool.replace(".", "-"), execution_id=run).json()
        for tool in ["customer.read", "report.create", "mail.prepare", "resource.delete"]
    ]
    pending = calls[2]
    assert (
        client.post("/calls/" + pending["id"] + "/approve", headers=headers(keys, "human")).status_code == 200
    )
    version = publish(
        client,
        keys,
        [
            rule("customer.read", "DENY"),
            rule("report.create", "REQUIRE_APPROVAL"),
            rule("mail.prepare", "ALLOW"),
            rule("resource.delete", "ALLOW"),
        ],
    )
    original = database_dump(store)

    def forbidden(*args):
        raise AssertionError("Read-only endpoint attempted tool execution")

    monkeypatch.setattr(store, "execute", forbidden)
    response = compare(client, keys, run, version)
    assert response.status_code == 200
    body = response.json()
    assert body["summary"] == {"total": 4, "changed": 3, "indeterminate": 0}
    assert body["target_policy_integrity"] == "authenticated_creation_digest"
    destructive = body["items"][-1]
    assert destructive["alternative"]["policy_decision"] == "ALLOW"
    assert destructive["alternative"]["decision"] == "DENY"
    assert destructive["alternative"]["rule"] == "connector-disabled"
    assert destructive["changed"] is False
    assert body["items"][2]["original"]["decision"] == "REQUIRE_APPROVAL"
    assert compare(client, keys, run).json()["summary"]["changed"] == 0
    assert replay(client, keys, run).status_code == 200
    assert database_dump(store) == original


@pytest.mark.parametrize(
    "arguments,reason",
    [
        (None, "original_arguments_unavailable_or_invalid"),
        ("not json", "original_arguments_unavailable_or_invalid"),
        ('{"text":"altered"}', "request_commitment_mismatch"),
    ],
)
def test_comparison_missing_or_changed_arguments_is_indeterminate(env, arguments, reason):
    client, store, keys = env
    call = submit(client, keys).json()
    with store.transaction() as db:
        db.execute("UPDATE calls SET args=? WHERE id=?", (arguments, call["id"]))
    body = compare(client, keys, call["execution_id"]).json()
    assert body["summary"]["indeterminate"] == 1
    assert body["items"][0]["changed"] is None
    assert reason in body["items"][0]["alternative"]["missing_information"]


def test_comparison_binds_metadata_and_preserves_privacy(env):
    client, store, keys = env
    call = submit(client, keys, arguments={"text": "sensitive-not-in-history"}).json()
    assert "sensitive-not-in-history" not in replay(client, keys, call["execution_id"]).text
    assert "sensitive-not-in-history" not in compare(client, keys, call["execution_id"]).text
    with store.transaction() as db:
        db.execute("UPDATE calls SET decision='ALLOW' WHERE id=?", (call["id"],))
    item = compare(client, keys, call["execution_id"]).json()["items"][0]
    assert item["original"]["decision"] == "REQUIRE_APPROVAL"
    assert item["alternative"]["decision"] == "INDETERMINATE"


def test_comparison_snapshot_ignores_later_calls(env):
    client, _, keys = env
    run = start(client, keys)
    submit(client, keys, "customer.read", execution_id=run)
    cut = replay(client, keys, run).json()["snapshot"]
    submit(client, keys, "resource.delete", "later", execution_id=run)
    assert compare(client, keys, run, snapshot=cut).json()["summary"]["total"] == 1
    assert compare(client, keys, run).json()["summary"]["total"] == 2


def test_history_authorization_and_tenant_scope(env):
    client, store, keys = env
    call = submit(client, keys, "report.create").json()
    run = call["execution_id"]
    other = store.bootstrap("other")
    another_agent = store.bootstrap()
    for path in [
        "/executions",
        "/policies",
        f"/executions/{run}/replay",
        "/artifacts/" + call["result"]["artifact_id"],
    ]:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=headers(keys)).status_code == 403
    assert (
        client.post(
            f"/executions/{run}/compare", headers=headers(keys), json={"policy_version": 1}
        ).status_code
        == 403
    )
    assert replay(client, other, run).status_code == 404
    assert compare(client, other, run).status_code == 404
    assert submit(client, other, execution_id=run).status_code == 404
    assert submit(client, another_agent, execution_id=run).status_code == 404
    assert client.get("/executions", headers=headers(other, "human")).json()["items"] == []
    assert (
        client.get("/artifacts/" + call["result"]["artifact_id"], headers=headers(other, "human")).status_code
        == 404
    )
    assert (
        client.get("/artifacts/" + call["result"]["artifact_id"], headers=headers(keys, "human")).status_code
        == 200
    )
    version = publish(client, keys, [])
    other_run = start(client, other)
    assert compare(client, other, other_run, version).status_code == 404


@pytest.mark.parametrize("endpoint", ["replay", "compare"])
def test_tampered_history_fails_closed(env, endpoint):
    client, store, keys = env
    call = submit(client, keys).json()
    with store.transaction() as db:
        db.execute("UPDATE events SET payload='{}' WHERE execution_id=?", (call["execution_id"],))
    response = (
        replay(client, keys, call["execution_id"])
        if endpoint == "replay"
        else compare(client, keys, call["execution_id"])
    )
    assert response.status_code == 409


def test_policy_integrity_and_unique_rules(env):
    client, store, keys = env
    call = submit(client, keys).json()
    r = rule("mail.prepare", "DENY")
    assert client.post("/policies", headers=headers(keys, "human"), json={"rules": [r, r]}).status_code == 422
    version = publish(client, keys, [r])
    with store.transaction() as db:
        db.execute("UPDATE policies SET body=? WHERE version=?", (canonical({"rules": []}), version))
    assert compare(client, keys, call["execution_id"], version).status_code == 409


def test_execution_and_policy_pagination_validation(env):
    client, _, keys = env
    ids = {start(client, keys) for _ in range(3)}
    seen, cursor = set(), None
    while True:
        response = client.get(
            "/executions",
            headers=headers(keys, "human"),
            params={"limit": 1, **({"before": cursor} if cursor else {})},
        ).json()
        seen.update(i["id"] for i in response["items"])
        cursor = response["next_cursor"]
        if cursor is None:
            break
    assert seen == ids
    publish(client, keys, [])
    assert (
        client.get("/policies", headers=headers(keys, "human"), params={"limit": 1}).json()["next_cursor"]
        == 2
    )
    assert (
        client.get("/policies", headers=headers(keys, "human"), params={"before": 2}).json()["items"][0][
            "version"
        ]
        == 1
    )
    assert replay(client, keys, next(iter(ids)), limit=201).status_code == 422
    assert replay(client, keys, next(iter(ids)), after=-1).status_code == 422
    assert compare(client, keys, next(iter(ids)), version="1").status_code == 422


def test_idempotency_cannot_move_a_call_between_executions(env):
    client, _, keys = env
    a, b = start(client, keys), start(client, keys)
    first = submit(client, keys, execution_id=a)
    assert submit(client, keys, execution_id=a).json() == first.json()
    assert submit(client, keys, execution_id=b).status_code == 409


def test_v1_migration_preserves_legacy_history_and_integrity(tmp_path):
    key = b"x" * 32
    (tmp_path / "evidence.key").write_bytes(key)
    arguments = {"tool": "mail.prepare", "resource": "customer-001", "arguments": {}}
    fingerprint = hmac.new(key, b"call:" + canonical(arguments).encode(), hashlib.sha256).hexdigest()
    id = "a" * 32
    event = {
        "time": 1000,
        "type": "policy.decided",
        "call_id": id,
        "agent": "agent",
        **{k: arguments[k] for k in ["tool", "resource"]},
        "arguments_digest": fingerprint,
        "decision": "REQUIRE_APPROVAL",
        "rule": "mail.prepare",
        "policy_version": 1,
    }
    payload = canonical(event)
    previous = "0" * 64
    mac = hmac.new(key, ("local" + previous + payload).encode(), hashlib.sha256).hexdigest()
    with sqlite3.connect(tmp_path / "aegis.db") as db:
        db.executescript((Path(__file__).parent / "migrations/001_initial.sql").read_text())
        db.execute("PRAGMA user_version=1")
        db.execute("INSERT INTO principals VALUES(?,?,?,?)", (digest("operator"), "human", "local", "human"))
        db.execute(
            "INSERT INTO policies VALUES(?,?,?)",
            ("local", 1, canonical({"rules": [rule("mail.prepare", "REQUIRE_APPROVAL")]})),
        )
        db.execute(
            "INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                id,
                "local",
                "agent",
                "legacy",
                fingerprint,
                "mail.prepare",
                "customer-001",
                "{}",
                1,
                "REQUIRE_APPROVAL",
                "mail.prepare",
                "waiting",
                1000,
                1300,
                None,
            ),
        )
        db.execute(
            "INSERT INTO events(workspace,payload,previous,mac) VALUES(?,?,?,?)",
            ("local", payload, previous, mac),
        )
    client = TestClient(create_app(tmp_path))
    keys = {"human": "operator"}
    assert client.get("/evidence", headers=headers(keys, "human")).json()["valid"]
    assert replay(client, keys, id).json()["frame"][0]["state"] == "waiting"
    assert compare(client, keys, id).json()["summary"] == {"total": 1, "changed": 0, "indeterminate": 0}
    with sqlite3.connect(tmp_path / "aegis.db") as db:
        assert db.execute("SELECT payload FROM events").fetchone()[0] == payload
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3


def test_approval_rechecks_latest_policy_and_replays_revocation(env):
    client, store, keys = env
    call = submit(client, keys).json()
    version = publish(client, keys, [rule("mail.prepare", "DENY")])
    response = client.post("/calls/" + call["id"] + "/approve", headers=headers(keys, "human"))
    assert response.status_code == 200 and response.json()["state"] == "revoked"
    assert response.json()["version"] == 1
    history = replay(client, keys, call["execution_id"]).json()
    assert history["frame"][0]["state"] == "revoked"
    assert history["events"][-1]["event"]["checked_policy_version"] == version
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0
    assert client.get("/calls/" + call["id"], headers=headers(keys, "human")).json()["state"] == "revoked"


def test_approval_rejects_corrupted_arguments_without_consuming_it(env):
    client, store, keys = env
    call = submit(client, keys, arguments={"text": "original"}).json()
    with store.transaction() as db:
        db.execute("UPDATE calls SET args=? WHERE id=?", (canonical({"text": "altered"}), call["id"]))
    before = database_dump(store)
    response = client.post("/calls/" + call["id"] + "/approve", headers=headers(keys, "human"))
    assert response.status_code == 409
    assert database_dump(store) == before


def test_interleaved_executions_and_deleted_chain_link(env):
    client, store, keys = env
    a, b = start(client, keys), start(client, keys)
    submit(client, keys, "customer.read", "a", execution_id=a)
    submit(client, keys, "report.create", "b", execution_id=b)
    assert replay(client, keys, a).status_code == replay(client, keys, b).status_code == 200
    with store.transaction() as db:
        # Removing an interior event breaks a retained successor link.
        db.execute("DELETE FROM events WHERE seq=(SELECT MIN(seq) FROM events WHERE execution_id=?)", (b,))
    assert replay(client, keys, a).status_code == 409


def test_unknown_recorded_engine_is_indeterminate(env, monkeypatch):
    client, store, keys = env
    original = store.event

    def future_event(db, workspace, payload):
        if payload["type"] == "policy.decided":
            payload = {**payload, "engine_version": "future-v9"}
        original(db, workspace, payload)

    monkeypatch.setattr(store, "event", future_event)
    call = submit(client, keys).json()
    alternative = compare(client, keys, call["execution_id"]).json()["items"][0]["alternative"]
    assert alternative["decision"] == "INDETERMINATE"
    assert "unsupported_recorded_engine" in alternative["missing_information"]

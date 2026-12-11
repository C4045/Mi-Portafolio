import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import create_app
from domain import evaluate
from storage import Store


def headers(keys, role="agent"):
    return {"Authorization": "Bearer " + keys[role]}


def submit(client, keys, tool="mail.prepare", key="one", **extra):
    return client.post(
        "/calls",
        headers=headers(keys),
        json={
            "key": key,
            "tool": tool,
            "resource": "customer-001",
            **extra,
        },
    )


def test_identity_and_roles(env):
    client, _, keys = env
    assert client.get("/calls").status_code == 401
    assert client.get("/calls", headers=headers(keys)).status_code == 403
    assert client.post("/policies", headers=headers(keys), json={"rules": []}).status_code == 403
    assert (
        client.post(
            "/calls",
            headers=headers(keys, "human"),
            json={
                "key": "one",
                "tool": "customer.read",
                "resource": "customer-001",
            },
        ).status_code
        == 403
    )


def test_real_effect_and_idempotency(env):
    client, store, keys = env
    assert submit(client, keys, "customer.read").json()["result"]["customer"]["id"] == "customer-001"
    first = submit(client, keys, "report.create", "report", arguments={"text": "Private text"})
    second = submit(client, keys, "report.create", "report", arguments={"text": "Private text"})
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert submit(client, keys, "report.create", "report", arguments={"text": "changed"}).status_code == 409
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 1
        assert "Private text" in db.execute("SELECT body FROM artifacts").fetchone()[0]
        assert keys["agent"] not in json.dumps([tuple(r) for r in db.execute("SELECT * FROM principals")])


def test_concurrent_approval_consumed_once(env):
    client, store, keys = env
    row = submit(client, keys).json()
    assert row["state"] == "waiting"

    def approve(_):
        return client.post("/calls/" + row["id"] + "/approve", headers=headers(keys, "human")).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(approve, range(2))) == [200, 409]
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 1


def test_approval_bound_to_original_arguments(env):
    client, store, keys = env
    row = submit(client, keys, arguments={"text": "original"}).json()
    response = client.post(
        "/calls/" + row["id"] + "/approve",
        headers=headers(keys, "human"),
        json={"arguments": {"text": "injected"}},
    )
    assert response.status_code == 200
    with store.transaction() as db:
        assert json.loads(db.execute("SELECT body FROM artifacts").fetchone()[0])["text"] == "original"


def test_tenant_isolation_and_expiry(env):
    client, store, keys = env
    other = store.bootstrap("other")
    row = submit(client, keys).json()
    assert client.post("/calls/" + row["id"] + "/approve", headers=headers(other, "human")).status_code == 404
    own_evidence = client.get("/evidence", headers=headers(other, "human")).json()
    assert own_evidence["count"] == 1
    assert own_evidence["events"][0]["type"] == "policy.created"
    with store.transaction() as db:
        db.execute("UPDATE calls SET expires=0 WHERE id=?", (row["id"],))
    assert (
        client.post("/calls/" + row["id"] + "/approve", headers=headers(keys, "human")).json()["state"]
        == "expired"
    )
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0


@pytest.mark.parametrize("action,state", [("reject", "rejected"), ("cancel", "cancelled")])
def test_resolve_without_execution(env, action, state):
    client, _, keys = env
    row = submit(client, keys).json()
    assert (
        client.post("/calls/" + row["id"] + "/" + action, headers=headers(keys, "human")).json()["state"]
        == state
    )


def test_scope_validation_and_rate_limit(env):
    client, _, keys = env
    assert submit(client, keys, "resource.delete").json()["state"] == "denied"
    assert (
        submit(client, keys, "customer.read", "outside", resource="customer-002").json()["state"] == "denied"
    )
    assert submit(client, keys, arguments={"path": "../../secret"}).status_code == 422
    for index in range(28):
        assert submit(client, keys, "customer.read", f"r{index}").status_code == 201
    assert submit(client, keys, "customer.read", "limited").status_code == 429


def test_policy_versions_and_safety_ceiling(env):
    client, _, keys = env
    rule = {
        "id": "unsafe",
        "priority": 100,
        "tool": "resource.delete",
        "resource": "customer-001",
        "decision": "ALLOW",
    }
    assert (
        client.post("/policies", headers=headers(keys, "human"), json={"rules": [rule]}).json()["version"]
        == 2
    )
    assert submit(client, keys, "resource.delete").json()["rule"] == "connector-disabled"
    assert submit(client, keys, "customer.read", "default").json()["rule"] == "default-deny"
    deny = {**rule, "id": "deny", "decision": "DENY"}
    assert evaluate({"rules": [rule, deny]}, rule["tool"], rule["resource"]) == ("DENY", "deny")


def test_evidence_redaction_and_tamper_detection(env):
    client, store, keys = env
    submit(client, keys, arguments={"text": "secret-not-for-audit"})
    evidence = client.get("/evidence", headers=headers(keys, "human")).json()
    assert evidence["valid"] and evidence["count"] == 3
    assert "secret-not-for-audit" not in json.dumps(evidence)
    with store.transaction() as db:
        db.execute("UPDATE events SET payload=?", ('{"type":"altered"}',))
    assert client.get("/evidence", headers=headers(keys, "human")).json()["valid"] is False
    with store.transaction() as db:
        db.execute("UPDATE events SET payload='not json'")
    response = client.get("/evidence", headers=headers(keys, "human"))
    assert response.status_code == 200 and response.json()["valid"] is False


def test_restart_and_schema_version(env):
    client, store, keys = env
    row = submit(client, keys).json()
    restarted = TestClient(create_app(store.root))
    assert restarted.get("/calls", headers=headers(keys, "human")).json()[0]["id"] == row["id"]
    with store.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        db.execute("PRAGMA user_version=99")
    with pytest.raises(RuntimeError, match="Unsupported database schema"):
        Store(store.root)

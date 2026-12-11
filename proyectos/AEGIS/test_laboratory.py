import json

from domain import ConnectorUnavailable, canonical
from laboratory import CASES, run_case
from test_core import headers, submit


def launch(client, keys):
    response = client.post("/laboratory/runs", headers=headers(keys, "human"), json={})
    assert response.status_code == 201, response.text
    return response.json()


def test_all_defensive_cases_and_parent_isolation(env):
    client, store, keys = env
    submit(client, keys, "report.create")

    def snapshot():
        with store.transaction(write=False) as db:
            return {
                table: [tuple(r) for r in db.execute("SELECT * FROM " + table)]
                for table in ["principals", "policies", "calls", "artifacts", "executions"]
            }

    before = snapshot()
    report = launch(client, keys)
    assert report["summary"] == {"total": 14, "passed": 14, "failed": 0}
    assert {case["id"] for case in report["cases"]} == set(CASES)
    assert all(case["checks"] and case["duration_ms"] >= 0 for case in report["cases"])
    assert report["report_integrity"] == "authenticated_creation_digest"
    assert snapshot() == before
    assert client.get("/evidence", headers=headers(keys, "human")).json()["valid"]
    assert client.get("/laboratory/runs/" + report["id"], headers=headers(keys, "human")).json() == report
    fixture = next(case for case in report["cases"] if case["id"] == "audit-tamper")
    assert fixture["evidence"]["retained_chain_valid"] is False  # intentional tamper was actually detected
    assert "Bearer" not in json.dumps(report) and keys["human"] not in json.dumps(report)
    assert (
        client.get("/laboratory/runs", headers=headers(keys, "human")).json()["items"][0]["id"]
        == report["id"]
    )


def test_laboratory_authentication_roles_and_workspace_scope(env):
    client, store, keys = env
    assert client.post("/laboratory/runs", json={}).status_code == 401
    assert client.post("/laboratory/runs", headers=headers(keys), json={}).status_code == 403
    assert (
        client.post(
            "/laboratory/runs", headers=headers(keys, "human"), json={"target": "https://example.invalid"}
        ).status_code
        == 422
    )
    report = launch(client, keys)
    other = store.bootstrap("other")
    path = "/laboratory/runs/" + report["id"]
    assert client.get(path, headers=headers(keys)).status_code == 403
    assert client.get(path, headers=headers(other, "human")).status_code == 404
    assert client.get("/laboratory/runs", headers=headers(other, "human")).json()["items"] == []


def test_modified_report_fails_integrity_check(env):
    client, store, keys = env
    report = launch(client, keys)
    with store.transaction() as db:
        db.execute(
            "UPDATE lab_runs SET report=?,digest=? WHERE id=?",
            (canonical({"summary": "forged"}), "forged", report["id"]),
        )
    response = client.get("/laboratory/runs/" + report["id"], headers=headers(keys, "human"))
    assert response.status_code == 409


def test_negative_control_cannot_be_reported_as_pass(tmp_path, monkeypatch):
    import laboratory

    monkeypatch.setattr(laboratory, "submit_call", lambda *args: {"state": "denied"})
    report = run_case("baseline", tmp_path)
    assert report["status"] == "FAIL" and report["error"] == "authorized_read"
    assert report["checks"][0]["passed"] is False


def test_active_and_rate_limits_and_interrupted_state(env):
    client, store, keys = env
    import time

    with store.transaction() as db:
        db.execute("INSERT INTO lab_runs VALUES(?,?,?,?,?)", ("active", "local", time.time(), None, None))
    assert client.post("/laboratory/runs", headers=headers(keys, "human"), json={}).status_code == 409
    with store.transaction() as db:
        db.execute("UPDATE lab_runs SET created=0 WHERE id=?", ("active",))
        for i in range(3):
            db.execute(
                "INSERT INTO lab_runs VALUES(?,?,?,?,?)", (str(i), "local", time.time(), "{}", "fixture")
            )
    assert (
        client.get("/laboratory/runs/active", headers=headers(keys, "human")).json()["status"]
        == "interrupted"
    )
    assert client.post("/laboratory/runs", headers=headers(keys, "human"), json={}).status_code == 429


def test_controlled_failure_persists_and_replays_without_partial_effect(env, monkeypatch):
    client, store, keys = env

    def unavailable(db, row):
        db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", ("partial", "local", "report.create", "{}"))
        raise ConnectorUnavailable("Upstream internal secret must never appear")

    monkeypatch.setattr(store, "execute", unavailable)
    response = submit(client, keys, "report.create")
    assert response.status_code == 201 and response.json()["state"] == "failed"
    assert "secret" not in response.text
    call = response.json()
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0
    history = client.get(
        "/executions/" + call["execution_id"] + "/replay", headers=headers(keys, "human")
    ).json()
    assert history["frame"][0]["state"] == "failed"
    assert history["events"][-1]["event"]["type"] == "tool.failed"
    assert submit(client, keys, "report.create").json()["id"] == call["id"]

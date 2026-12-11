from test_core import headers


def test_ui_assets_and_no_secret_exposure(env):
    client, _, keys = env
    page = client.get("/app/")
    assert page.status_code == 200 and "AEGIS" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    assert keys["human"] not in page.text and keys["agent"] not in page.text
    assert client.get("/app/var/access.json").status_code == 404
    for path in ["/app/app.js", "/app/graph.js", "/app/style.css", "/app/tokens.css"]:
        assert client.get(path).status_code == 200
    assert client.get("/identity").status_code == 401
    assert client.get("/identity", headers=headers(keys)).status_code == 403
    identity = client.get("/identity", headers=headers(keys, "human")).json()
    assert identity["workspace"] == "local" and "token" not in identity


def test_operator_workflow_uses_gateway_policy_and_idempotency(env):
    client, store, keys = env
    human = headers(keys, "human")
    assert client.post("/workflows", json={}).status_code == 401
    assert client.post("/workflows", headers=headers(keys), json={}).status_code == 403
    response = client.post("/workflows", headers=human, json={"label": "UI workflow"})
    assert response.status_code == 201 and response.json()["mode"] == "deterministic"
    assert "token" not in response.text
    run = response.json()["id"]
    assert client.post(f"/workflows/{run}/steps/2", headers=human, json={}).status_code == 409
    results = [client.post(f"/workflows/{run}/steps/{i}", headers=human, json={}).json() for i in range(4)]
    assert [r["state"] for r in results] == ["succeeded", "succeeded", "waiting", "denied"]
    repeated = client.post(f"/workflows/{run}/steps/1", headers=human, json={}).json()
    assert repeated == results[1]
    other = store.bootstrap("other")
    assert (
        client.post(f"/workflows/{run}/steps/0", headers=headers(other, "human"), json={}).status_code == 404
    )
    assert client.post(f"/workflows/{run}/steps/4", headers=human, json={}).status_code == 404
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 4
    assert client.get("/evidence", headers=human).json()["valid"]


def test_operator_workflow_cannot_bypass_stricter_policy(env):
    client, store, keys = env
    human = headers(keys, "human")
    client.post("/policies", headers=human, json={"rules": []})
    run = client.post("/workflows", headers=human, json={}).json()["id"]
    for i in range(4):
        response = client.post(
            f"/workflows/{run}/steps/{i}", headers=human, json={"arguments": {"override": True}}
        )
        assert response.status_code == 200 and response.json()["state"] == "denied"
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0

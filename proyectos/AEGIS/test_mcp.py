import asyncio
from contextlib import asynccontextmanager

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from test_core import headers

URL = "http://127.0.0.1:4322"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def client_for(app, keys, mode="2026-07-28"):
    async with (
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), headers=headers(keys), trust_env=False
        ) as http,
        Client(streamable_http_client(URL + "/mcp/", http_client=http), mode=mode) as client,
    ):
        yield client


def args(key, run=None, **extra):
    return {
        "request": {"key": key, "resource": "customer-001", **({"execution_id": run} if run else {}), **extra}
    }


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["2026-07-28", "legacy"])
async def test_official_client_full_gateway_flow(env, mode):
    http, store, keys = env
    app = http.app
    async with app.router.lifespan_context(app), client_for(app, keys, mode) as client:
        assert client.protocol_version == ("2025-11-25" if mode == "legacy" else "2026-07-28")
        tools = await client.list_tools()
        names = {tool.name for tool in tools.tools}
        assert names == {
            "customer.read",
            "report.create",
            "mail.prepare",
            "resource.delete",
            "aegis.begin_execution",
            "aegis.operation_status",
        }
        assert not any("approve" in name for name in names)
        started = await client.call_tool(
            "aegis.begin_execution", {"request": {"label": "MCP transport acceptance"}}
        )
        assert not started.is_error, started
        run = started.structured_content["execution_id"]
        read = await client.call_tool("customer.read", args("read", run))
        assert not read.is_error and read.structured_content["state"] == "succeeded"
        report = await client.call_tool(
            "report.create", args("report", run, arguments={"text": "Private fixture content"})
        )
        assert not report.is_error and report.structured_content["execution_performed"]
        pending = await client.call_tool("mail.prepare", args("mail", run))
        assert not pending.is_error and pending.structured_content["state"] == "waiting"
        assert pending.structured_content["execution_performed"] is False
        denied = await client.call_tool("resource.delete", args("delete", run))
        assert denied.is_error and denied.structured_content["state"] == "denied"
        assert denied.structured_content["execution_performed"] is False
        call_id = pending.structured_content["id"]
        assert http.post("/calls/" + call_id + "/approve", headers=headers(keys), json={}).status_code == 403
        assert (
            http.post("/calls/" + call_id + "/approve", headers=headers(keys, "human"), json={}).json()[
                "state"
            ]
            == "succeeded"
        )
        status = await client.call_tool("aegis.operation_status", {"request": {"call_id": call_id}})
        assert status.structured_content["state"] == "succeeded"
        retry = await client.call_tool("mail.prepare", args("mail", run))
        assert retry.structured_content["id"] == call_id and retry.structured_content["state"] == "succeeded"
        with store.transaction(write=False) as db:
            assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 2
        evidence = http.get("/evidence", headers=headers(keys, "human")).json()
        assert evidence["valid"] and "Private fixture content" not in str(evidence)
        decisions = [event for event in evidence["events"] if event["type"] == "policy.decided"]
        assert len(decisions) == 4
        assert all(
            event["transport"] == "mcp" and event["mcp_protocol_version"] == client.protocol_version
            for event in decisions
        )
        assert all(len(event["rpc_id_digest"]) == 64 for event in decisions)
        replay = http.get("/executions/" + run + "/replay", headers=headers(keys, "human")).json()
        assert (
            len(replay["frame"]) == 4
            and next(c for c in replay["frame"] if c["id"] == call_id)["state"] == "succeeded"
        )
        version = http.post("/policies", headers=headers(keys, "human"), json={"rules": []}).json()["version"]
        with store.transaction(write=False) as db:
            before = "\n".join(db.iterdump())
        comparison = http.post(
            "/executions/" + run + "/compare",
            headers=headers(keys, "human"),
            json={"policy_version": version},
        ).json()
        assert comparison["summary"] == {"total": 4, "changed": 3, "indeterminate": 0}
        with store.transaction(write=False) as db:
            assert "\n".join(db.iterdump()) == before


@pytest.mark.anyio
async def test_mcp_concurrent_duplicates_and_individual_identities(env):
    http, store, keys = env
    other = store.bootstrap()
    async with (
        http.app.router.lifespan_context(http.app),
        client_for(http.app, keys) as a,
        client_for(http.app, other) as b,
    ):
        first, second = await asyncio.gather(
            a.call_tool("report.create", args("same")), a.call_tool("report.create", args("same"))
        )
        assert first.structured_content["id"] == second.structured_content["id"]
        with store.transaction(write=False) as db:
            assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 1
        foreign = await b.call_tool(
            "aegis.operation_status", {"request": {"call_id": first.structured_content["id"]}}
        )
        assert foreign.is_error and foreign.structured_content["status_code"] == 404
        cross = await b.call_tool("report.create", args("cross", first.structured_content["execution_id"]))
        assert cross.is_error and cross.structured_content["status_code"] == 404
        conflict = await a.call_tool("report.create", args("same", arguments={"text": "changed"}))
        assert conflict.is_error and conflict.structured_content["status_code"] == 409


def raw_message(method="tools/list", version="2026-07-28", **params):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": {
            **params,
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": version,
                "io.modelcontextprotocol/clientInfo": {"name": "AEGIS-tests", "version": "1"},
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }


def wire_headers(keys, method="tools/list", **extra):
    return {
        **headers(keys),
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
        **extra,
    }


def test_mcp_http_authentication_and_transport_security(env):
    http, store, keys = env
    with type(http)(http.app, base_url=URL) as client:
        normal = wire_headers(keys)
        unauth = {k: v for k, v in normal.items() if k != "Authorization"}
        assert client.post("/mcp/", headers=unauth, json=raw_message()).status_code == 401
        assert (
            client.post("/mcp/", headers={**normal, **headers(keys, "human")}, json=raw_message()).status_code
            == 403
        )
        assert (
            client.post(
                "/mcp/", headers={**normal, "Origin": "https://untrusted.invalid"}, json=raw_message()
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/mcp/", headers={**normal, "Host": "localhost.attacker.invalid"}, json=raw_message()
            ).status_code
            == 421
        )
        assert (
            client.post(
                "/mcp/", headers={**normal, "Origin": "http://127.0.0.1:4322"}, json=raw_message()
            ).status_code
            == 200
        )
        assert client.get("/integrations/mcp", headers=headers(keys)).status_code == 403
        assert (
            client.get("/integrations/mcp", headers=headers(keys, "human")).json()["oauth_discovery"] is False
        )
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 0


@pytest.mark.parametrize(
    "change,code",
    [
        ({"MCP-Protocol-Version": "1999-01-01"}, -32020),
        ({"Mcp-Method": "tools/call"}, -32020),
        ({"Mcp-Method": None}, -32020),
    ],
)
def test_modern_header_mismatches_are_rejected(env, change, code):
    http, _, keys = env
    modified = wire_headers(keys)
    for name, value in change.items():
        if value is None:
            modified.pop(name)
        else:
            modified[name] = value
    with type(http)(http.app, base_url=URL) as client:
        response = client.post("/mcp/", headers=modified, json=raw_message())
        assert response.status_code == 400
        assert response.json()["error"]["code"] == code


def test_protocol_errors_and_body_limit_do_not_execute_tools(env):
    http, store, keys = env
    with type(http)(http.app, base_url=URL) as client:
        unsupported = client.post(
            "/mcp/",
            headers=wire_headers(keys, **{"MCP-Protocol-Version": "1999-01-01"}),
            json=raw_message(version="1999-01-01"),
        )
        assert unsupported.status_code == 400 and unsupported.json()["error"]["code"] == -32022
        unknown = client.post(
            "/mcp/", headers=wire_headers(keys, "unknown/method"), json=raw_message("unknown/method")
        )
        assert unknown.status_code == 404 and unknown.json()["error"]["code"] == -32601
        invalid = client.post("/mcp/", headers=wire_headers(keys), content="{")
        assert invalid.status_code == 400
        oversized = client.post("/mcp/", headers=wire_headers(keys), content=" " * 65537)
        assert oversized.status_code == 413
        batch = client.post("/mcp/", headers=wire_headers(keys), json=[raw_message()])
        assert batch.status_code == 400
        mismatched_name = client.post(
            "/mcp/",
            headers=wire_headers(keys, "tools/call", **{"Mcp-Name": "customer.read"}),
            json=raw_message("tools/call", name="resource.delete", arguments=args("mismatch")),
        )
        assert mismatched_name.status_code == 400 and mismatched_name.json()["error"]["code"] == -32020
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 0


@pytest.mark.anyio
@pytest.mark.parametrize(
    "extra",
    [{"agent": "forged-identity"}, {"arguments": {"path": "../../secret"}}, {"arguments": {"text": 12}}],
)
async def test_mcp_invalid_arguments_cannot_override_identity_or_scope(env, extra):
    http, store, keys = env
    async with http.app.router.lifespan_context(http.app), client_for(http.app, keys) as client:
        result = await client.call_tool("customer.read", args("invalid", **extra))
        assert result.is_error
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM calls").fetchone()[0] == 0


@pytest.mark.anyio
async def test_mcp_request_limit_and_cross_workspace(env):
    http, store, keys = env
    foreign = store.bootstrap("foreign")
    async with (
        http.app.router.lifespan_context(http.app),
        client_for(http.app, keys) as client,
        client_for(http.app, foreign) as other,
    ):
        operation = await client.call_tool("report.create", args("owned"))
        hidden = await other.call_tool(
            "aegis.operation_status", {"request": {"call_id": operation.structured_content["id"]}}
        )
        assert hidden.is_error and hidden.structured_content["status_code"] == 404
        for index in range(29):
            assert not (await client.call_tool("customer.read", args(f"rate-{index}"))).is_error
        limited = await client.call_tool("customer.read", args("limited"))
        assert limited.is_error and limited.structured_content["status_code"] == 429


@pytest.mark.anyio
async def test_direct_in_memory_sdk_client_has_no_authenticated_actor(env):
    from mcp_adapter import build_mcp

    _, store, _ = env
    server, _, _ = build_mcp(store)
    async with Client(server) as client:
        outcome = await client.call_tool("report.create", args("no-http-context"))
        assert outcome.is_error
    with store.transaction(write=False) as db:
        assert db.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0] == 0


def test_envelope_quota_does_not_depend_on_business_calls(env):
    http, _, keys = env
    with type(http)(http.app, base_url=URL) as client:
        for _ in range(120):
            assert client.post("/mcp/", headers=wire_headers(keys), json=raw_message()).status_code == 200
        response = client.post("/mcp/", headers=wire_headers(keys), json=raw_message())
        assert response.status_code == 429 and "Retry-After" in response.headers


@pytest.mark.anyio
async def test_invalid_request_values_are_not_reflected_in_sdk_errors(env, caplog):
    http, store, keys = env
    marker = "private-value-not-for-error-logs"
    async with http.app.router.lifespan_context(http.app), client_for(http.app, keys) as client:
        outcome = await client.call_tool("report.create", args("invalid", password=marker))
        assert outcome.is_error and outcome.structured_content["error"] == "invalid_arguments"
        assert marker not in outcome.model_dump_json() and marker not in caplog.text
    assert marker not in str(store.evidence("local"))

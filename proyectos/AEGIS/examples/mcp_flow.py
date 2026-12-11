"""Official MCP client over loopback TCP, using an agent-only credential file.

Run from the AEGIS directory while its API is running. No operator token is read.
The draft remains pending until the operator approves through the application.
"""

import asyncio
import json
import secrets
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def main():
    token = json.loads(Path("var/agent-access.json").read_text(encoding="utf-8"))["agent"]
    async with (
        httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}, trust_env=False, timeout=15) as http,
        Client(
            streamable_http_client("http://127.0.0.1:4322/mcp/", http_client=http), mode="2026-07-28"
        ) as client,
    ):
        tools = await client.list_tools()
        print("Official SDK connected; protocol:", client.protocol_version, "tools:", len(tools.tools))
        group = await client.call_tool(
            "aegis.begin_execution", {"request": {"label": "MCP · Official Python SDK"}}
        )
        if group.is_error:
            raise RuntimeError("Gateway refused execution creation")
        run = group.structured_content["execution_id"]
        for name in ["customer.read", "report.create", "mail.prepare", "resource.delete"]:
            response = await client.call_tool(
                name,
                {"request": {"key": secrets.token_hex(12), "resource": "customer-001", "execution_id": run}},
            )
            result = response.structured_content
            print(
                name,
                result.get("state", result.get("error")),
                "executed:",
                result.get("execution_performed", False),
            )
        print("Execution recorded:", run)
        print(
            "Open AEGIS operator UI to inspect the graph, approve the pending draft, replay and compare policies."
        )


if __name__ == "__main__":
    asyncio.run(main())

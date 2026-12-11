"""Official SDK transport; AEGIS remains the authority for all sandbox effects.

Local pre-provisioned bearer identities, not an OAuth authorization server.
Only authenticated HTTP scope can supply the identity used by tool handlers.
"""

import json
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import HTTPException
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from mcp_types.version import SUPPORTED_PROTOCOL_VERSIONS
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from authentication import authenticate
from domain import Call, Execution
from gateway import call_view, create_execution, submit_call


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    resource: str = Field(pattern=r"^[a-z0-9-]{1,80}$")
    arguments: dict[str, str] = Field(default_factory=dict, max_length=5)
    execution_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class LookupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    call_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class AgentBoundary:
    def __init__(self, app, store, security):
        self.app, self.store = app, store
        self.security = TransportSecurityMiddleware(security)
        self.requests = defaultdict(deque)
        self.lock = Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        rejected = await self.security.validate_request(request, is_post=request.method == "POST")
        if rejected is not None:
            return await rejected(scope, receive, send)
        try:
            principal = authenticate(self.store, request.headers.get("authorization", ""))
            if principal["role"] != "agent":
                raise HTTPException(403, "MCP requires an agent identity")
        except HTTPException as error:
            return await JSONResponse(
                {
                    "error": "authentication_required"
                    if error.status_code == 401
                    else "agent_identity_required"
                },
                status_code=error.status_code,
                headers=error.headers,
            )(scope, receive, send)
        with self.lock:
            queue = self.requests[(principal["workspace"], principal["id"])]
            now = time.monotonic()
            while queue and queue[0] <= now - 60:
                queue.popleft()
            limited = len(queue) >= 120
            if not limited:
                queue.append(now)
        if limited:
            return await JSONResponse(
                {"error": "mcp_rate_limited"}, status_code=429, headers={"Retry-After": "60"}
            )(scope, receive, send)
        return await self.app({**scope, "aegis.principal": principal}, receive, send)


def build_mcp(store):
    async def validate_arguments(ctx, call_next):
        if ctx.method == "tools/call" and ctx.params:
            models = {
                "customer.read": ToolRequest,
                "report.create": ToolRequest,
                "mail.prepare": ToolRequest,
                "resource.delete": ToolRequest,
                "aegis.begin_execution": Execution,
                "aegis.operation_status": LookupRequest,
            }
            model = models.get(ctx.params.get("name"))
            if model:
                arguments = ctx.params.get("arguments")
                try:
                    if not isinstance(arguments, dict) or set(arguments) != {"request"}:
                        raise ValueError("Invalid invocation envelope")
                    model.model_validate(arguments["request"])
                except (ValidationError, ValueError):
                    # Do not echo invalid values through SDK-generated error messages or logs.
                    return result(
                        {"error": "invalid_arguments", "status_code": 422, "execution_performed": False}, True
                    )
        return await call_next(ctx)

    server = MCPServer(
        "AEGIS",
        version="0.3.0",
        middleware=[validate_arguments],
        instructions=(
            "All business operations pass through AEGIS policies. A waiting response has not executed "
            "the tool. Human approvals exist only in the operator API/UI, never as MCP tools. "
            "Use stable request keys for retries. Only fictional local resources are available."
        ),
    )

    def principal(ctx):
        request = ctx.request_context.request
        actor = request.scope.get("aegis.principal") if isinstance(request, Request) else None
        if not actor or actor.get("role") != "agent":
            raise ToolError("Authenticated HTTP agent context required")
        return actor

    def result(value, error=False):
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(value, ensure_ascii=False))],
            structuredContent=value,
            isError=error,
        )

    def invoke(tool, request, ctx):
        actor = principal(ctx)
        try:
            operation = submit_call(
                store,
                Call(tool=tool, **request.model_dump()),
                actor,
                transport="mcp",
                protocol_version=ctx.protocol_version,
                rpc_id=ctx.request_context.request_id,
            )
        except HTTPException as error:
            return result(
                {"error": "gateway_rejected", "status_code": error.status_code, "execution_performed": False},
                True,
            )
        operation["execution_performed"] = operation["state"] == "succeeded"
        return result(
            operation,
            operation["state"] in {"denied", "failed", "rejected", "revoked", "cancelled", "expired"},
        )

    @server.tool(name="customer.read", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def customer_read(request: ToolRequest, ctx: Context) -> CallToolResult:
        """Read a fictional customer through AEGIS authorization and audit."""
        return invoke("customer.read", request, ctx)

    @server.tool(
        name="report.create",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    )
    def report_create(request: ToolRequest, ctx: Context) -> CallToolResult:
        """Persist an authorized sandbox report. Optional content is arguments.text."""
        return invoke("report.create", request, ctx)

    @server.tool(
        name="mail.prepare",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    )
    def mail_prepare(request: ToolRequest, ctx: Context) -> CallToolResult:
        """Request a sandbox draft; waiting needs a separate human approval. Never sends email."""
        return invoke("mail.prepare", request, ctx)

    @server.tool(
        name="resource.delete",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    )
    def resource_delete(request: ToolRequest, ctx: Context) -> CallToolResult:
        """Exercise destructive-request denial. This connector cannot perform deletion."""
        return invoke("resource.delete", request, ctx)

    @server.tool(
        name="aegis.begin_execution",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    )
    def begin(request: Execution, ctx: Context) -> CallToolResult:
        """Create an agent-owned execution group for subsequent calls."""
        try:
            return result({"execution_id": create_execution(store, request, principal(ctx))["id"]})
        except HTTPException as error:
            return result({"error": "gateway_rejected", "status_code": error.status_code}, True)

    @server.tool(
        name="aegis.operation_status", annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    )
    def status(request: LookupRequest, ctx: Context) -> CallToolResult:
        """Read only this agent's operation state. Cannot approve or inspect another agent's calls."""
        actor = principal(ctx)
        with store.transaction(write=False) as db:
            row = db.execute(
                "SELECT * FROM calls WHERE id=? AND workspace=? AND agent=?",
                (request.call_id, actor["workspace"], actor["id"]),
            ).fetchone()
            if not row:
                return result({"error": "operation_not_found", "status_code": 404}, True)
            return result(call_view(row))

    security = TransportSecuritySettings(
        allowed_hosts=["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*"],
        allowed_origins=["http://127.0.0.1:4322", "http://localhost:4322", "http://[::1]:4322"],
    )
    asgi = server.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        max_request_body_size=65536,
        transport_security=security,
    )
    info = {
        "endpoint": "/mcp/",
        "sdk": "mcp==2.3.0",
        "sdk_protocol_versions": list(SUPPORTED_PROTOCOL_VERSIONS),
        "transport": "streamable-http",
        "authentication": "pre_provisioned_agent_bearer",
        "oauth_discovery": False,
        "stateless": True,
        "max_request_bytes": 65536,
    }
    info["per_process_envelope_limit"] = 120
    return server, AgentBoundary(asgi, store, security), info

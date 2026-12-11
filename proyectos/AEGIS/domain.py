"""Request models, commitments and shared deterministic authorization semantics."""

import hashlib
import hmac
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ENGINE_VERSION = "exact-resource-v1"


class ConnectorUnavailable(Exception):
    """Controlled connector failure; never exposes arbitrary upstream error text."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def request_commitment(key, tool, resource, arguments):
    payload = {"tool": tool, "resource": resource, "arguments": arguments}
    return hmac.new(key, b"call:" + canonical(payload).encode(), hashlib.sha256).hexdigest()


def rpc_commitment(key, request_id):
    return hmac.new(key, b"mcp-rpc:" + canonical(request_id).encode(), hashlib.sha256).hexdigest()


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=60)
    priority: int = Field(ge=0, le=1000)
    tool: Literal["customer.read", "report.create", "mail.prepare", "resource.delete"]
    resource: str = Field(min_length=1, max_length=80)
    decision: Literal["ALLOW", "DENY", "REQUIRE_APPROVAL"]


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[Rule] = Field(max_length=30)

    @model_validator(mode="after")
    def unique_ids(self):
        if len({r.id for r in self.rules}) != len(self.rules):
            raise ValueError("Rule IDs must be unique")
        return self


class Call(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    tool: Literal["customer.read", "report.create", "mail.prepare", "resource.delete"]
    resource: str = Field(pattern=r"^[a-z0-9-]{1,80}$")
    arguments: dict = Field(default_factory=dict, max_length=5)
    execution_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class Execution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(default="Local execution", min_length=1, max_length=120)


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_version: int = Field(ge=1, strict=True)
    snapshot: int | None = Field(default=None, ge=0, strict=True)


def valid_arguments(tool, arguments):
    allowed = {
        "customer.read": set(),
        "report.create": {"text"},
        "mail.prepare": {"text"},
        "resource.delete": set(),
    }
    return (
        tool in allowed
        and isinstance(arguments, dict)
        and not set(arguments) - allowed[tool]
        and all(isinstance(v, str) and len(v) <= 2000 for v in arguments.values())
    )


def authorize(policy, tool, resource):
    decision, rule = evaluate(policy, tool, resource)
    result = {
        "decision": decision,
        "rule": rule,
        "policy_decision": decision,
        "policy_rule": rule,
        "engine_version": ENGINE_VERSION,
    }
    if resource != "customer-001":
        result.update(decision="DENY", rule="connector-scope")
    if tool == "resource.delete":
        result.update(decision="DENY", rule="connector-disabled")
    return result


def evaluate(policy, tool, resource):
    matches = [r for r in policy["rules"] if r["tool"] == tool and r["resource"] == resource]
    if not matches:
        return "DENY", "default-deny"
    top = max(r["priority"] for r in matches)
    # At equal priority deny wins, then approval; never rely on model text.
    rank = {"ALLOW": 0, "REQUIRE_APPROVAL": 1, "DENY": 2}
    rule = max((r for r in matches if r["priority"] == top), key=lambda r: (rank[r["decision"]], r["id"]))
    return rule["decision"], rule["id"]

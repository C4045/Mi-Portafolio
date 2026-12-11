"""Local HTTP acceptance flow in a separate fictional workspace; never prints tokens."""

import json
import secrets
import sys
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storage import Store

store = Store("var")
keys = store.bootstrap("acceptance-" + secrets.token_hex(8))


def request(path, role="human", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(
        "http://127.0.0.1:4322" + path,
        data=data,
        headers={
            "Authorization": "Bearer " + keys[role],
            "Content-Type": "application/json",
        },
    )
    with urlopen(req, timeout=10) as response:
        return json.load(response)


run = request("/executions", "agent", {"label": "Replay acceptance"})["id"]
calls = []
for tool in ["customer.read", "report.create", "mail.prepare", "resource.delete"]:
    calls.append(
        request(
            "/calls",
            "agent",
            {"key": secrets.token_hex(12), "tool": tool, "resource": "customer-001", "execution_id": run},
        )
    )
history = request(f"/executions/{run}/replay")
rules = [
    {"id": tool, "priority": 20, "tool": tool, "resource": "customer-001", "decision": decision}
    for tool, decision in [
        ("customer.read", "DENY"),
        ("report.create", "REQUIRE_APPROVAL"),
        ("mail.prepare", "ALLOW"),
        ("resource.delete", "ALLOW"),
    ]
]
version = request("/policies", body={"rules": rules})["version"]
with store.transaction(write=False) as db:
    before = "\n".join(db.iterdump())
comparison = request(
    f"/executions/{run}/compare", body={"policy_version": version, "snapshot": history["snapshot"]}
)
with store.transaction(write=False) as db:
    assert "\n".join(db.iterdump()) == before, "Comparison modified persisted data"
assert comparison["summary"] == {"total": 4, "changed": 3, "indeterminate": 0}
request("/calls/" + calls[2]["id"] + "/approve", body={})
assert request(f"/executions/{run}/replay?snapshot={history['snapshot']}") == history
latest = request(f"/executions/{run}/replay")
assert next(c for c in latest["frame"] if c["id"] == calls[2]["id"])["state"] == "succeeded"
assert request("/evidence")["valid"]
print(
    "HTTP acceptance PASS: four operations; three policy differences; unchanged database during comparison; frozen replay; valid evidence."
)

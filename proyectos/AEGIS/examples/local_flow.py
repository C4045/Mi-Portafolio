"""Exercise both personas locally. This is not an autonomous human approver."""

import json
import secrets
from pathlib import Path
from urllib.request import Request, urlopen

keys = json.loads(Path("var/access.json").read_text(encoding="utf-8"))


def request(path, role, body=None):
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


for tool in ["customer.read", "report.create", "mail.prepare", "resource.delete"]:
    call = request(
        "/calls",
        "agent",
        {
            "key": secrets.token_hex(12),
            "tool": tool,
            "resource": "customer-001",
        },
    )
    print(tool, call["state"])
    if call["state"] == "waiting":
        # Explicit local developer exercise with separate human credentials.
        call = request("/calls/" + call["id"] + "/approve", "human", {})
        print("operator approval:", call["state"])
proof = request("/evidence", "human")
print("Evidence:", proof["valid"], "events:", proof["count"])

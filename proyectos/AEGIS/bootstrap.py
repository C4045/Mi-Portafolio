"""Create local credentials once; never print bearer tokens."""

import json
from pathlib import Path

from storage import Store

if __name__ == "__main__":
    target = Path("var/access.json")
    if target.exists():
        raise SystemExit("Credentials already exist; refusing to overwrite.")
    credentials = Store("var").bootstrap()
    with target.open("x", encoding="utf-8") as output:
        json.dump(credentials, output)
    target.chmod(0o600)
    operator_target = Path("var/operator-access.json")
    with operator_target.open("x", encoding="utf-8") as output:
        json.dump({"human": credentials["human"]}, output)
    operator_target.chmod(0o600)
    agent_target = Path("var/agent-access.json")
    with agent_target.open("x", encoding="utf-8") as output:
        json.dump({"agent": credentials["agent"]}, output)
    agent_target.chmod(0o600)
    print("Local credentials created in ignored var/access.json. Keep this file private.")

# AEGIS

Agent Security & Execution Intelligence System. **Phase 5: native MCP integration with enforced gateway policies.**

AEGIS mediates structured tool requests independently of a language model. The current implementation includes a working local operator interface and API. It is not a production security boundary or a finished observability product. No model or paid service is required.

## Implemented

- Separate random bearer identities for an operator and an agent; only token hashes are stored in SQL.
- Workspace-scoped requests, policy versions, artifacts and evidence.
- Deterministic ALLOW / DENY / REQUIRE_APPROVAL decisions, exact tool/resource matching, priorities and default denial. At equal priority DENY wins, followed by approval.
- A non-configurable connector ceiling: only `customer-001`; destructive execution is disabled even if a policy allows it.
- Read a fictional customer; persist a report or an email draft in SQLite. **No email is sent.**
- Durable approvals with approve/reject/cancel and five-minute expiry, bound to the original agent/request/arguments/policy version. Resolution never accepts replacement arguments.
- Scoped idempotency keys, payload-conflict detection, 30 new accepted calls per agent per rolling minute, transactional effects and approval consumption.
- HMAC-chained, workspace-separated audit events; keyed request commitments avoid putting raw tool arguments in audit events.
- Versioned SQLite schema migration and OpenAPI documentation.
- Agent-owned execution groups, immutable timeline cuts, paginated event inspection and pure state projections for time/sequence seeking.
- Counterfactual policy evaluation on recorded requests, with original/alternative decisions, rule explanations, connector ceilings and explicit INDETERMINATE results.
- Authenticated policy creation digests for new policies, including bootstrap; legacy bootstrap policies are explicitly marked unanchored.
- Request commitment verification before effects, and a latest-policy check before human approval executes. A newly denied pending action becomes `revoked`.

## Architecture

```mermaid
flowchart LR
  Agent -->|bearer + structured call| API[FastAPI gateway]
  API --> Policy[Deterministic policy engine]
  Policy -->|DENY| Evidence[Chained evidence]
  Policy -->|REQUIRE_APPROVAL| Pending[SQL pending operation]
  Human[Authenticated operator] --> Pending
  Policy -->|ALLOW| Tools[Allowlisted local connectors]
  Pending -->|approve once| Tools
  Tools --> Data[(SQLite sandbox artifacts)]
  Tools --> Evidence
```

`domain.py`: request schemas, serialization, commitments and pure policy evaluation. `storage.py`: migrations, transactions, sandbox connectors and evidence writes. `gateway.py`: shared submission/approval services; `app.py`: authentication and API adapters. `history.py`: read-only timelines, state projections and comparisons. `test_core.py` / `test_history.py`: integration/security tests against isolated temporary databases.

## Run locally

Python 3.12+; no external database or model required. From this directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe bootstrap.py
.\.venv\Scripts\python.exe -m uvicorn app:create_app --factory --host 127.0.0.1 --port 4322
```

Open **http://127.0.0.1:4322/app/** for the application, or http://127.0.0.1:4322/docs for the API. Select **Open access file** and choose ignored `var/operator-access.json` (operator identity only), or paste the human token. The key stays in tab memory and is cleared on reload/sign-out; only the language preference is stored locally. Bootstrap writes separate operator access to `var/operator-access.json` and developer credentials to **ignored `var/access.json`**, refuses to overwrite an existing credential file, and never prints the tokens. Supply `Authorization: Bearer <agent token>` for `POST /calls`; use the human token for other protected endpoints. Protect the entire `var` directory with your operating system account permissions. There are no default passwords. No environment variables or `.env` secrets are required in this phase.

AEGIS now has its own `.venv`, installed cleanly from the pinned requirements. The Tamizora environment was preserved. Use `.venv/Scripts/python.exe` for this project; its previous borrowed interpreter does not contain the MCP SDK.

```powershell
python examples/local_flow.py
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
```

The example explicitly exercises **both local developer personas**. It reads the fictional customer, writes a report, requests and resolves approval for a draft, attempts a blocked deletion, then verifies evidence. It is not an AI agent making its own human approval decisions. The script talks only to the fixed loopback endpoint.

## API

| Endpoint | Identity | Purpose |
|---|---|---|
| `GET /health` | Public | Database connectivity |
| `POST /calls` | Agent | Evaluate and execute or create pending operation |
| `GET /calls` | Human | Latest 100 scoped operations |
| `POST /calls/{id}/approve` | Human | Consume pending approval and execute original request |
| `POST /calls/{id}/reject` | Human | Reject without executing |
| `POST /calls/{id}/cancel` | Human | Cancel without executing |
| `POST /policies` | Human | Append next policy version |
| `GET /evidence` | Human | Read events and verify the retained chain |
| `POST /executions` | Agent | Create an execution group owned by this agent |
| `GET /executions` | Human | Scoped chronological execution list with keyset pagination |
| `GET /executions/{id}/replay` | Human | Recorded timeline and projected state; no tool calls |
| `POST /executions/{id}/compare` | Human | Read-only evaluation against a stored policy version |
| `GET /policies` | Human | Paginated policy versions and content digests |
| `GET /calls/{id}` | Human | Inspect a historical operation |
| `GET /artifacts/{id}` | Human | Read a persisted sandbox report/draft |

Example body:

```json
{"key":"report-001","tool":"report.create","resource":"customer-001","arguments":{"text":"Fictional customer report"}}
```

`customer.read` and `resource.delete` accept no arguments. `report.create` and `mail.prepare` accept only optional `text`, at most 2,000 characters. There is no free-form SQL, command, URL, destination address or filesystem path input. Reusing a key with different arguments produces 409; identical requests return the original operation. Additional JSON supplied to approval endpoints is ignored and cannot replace stored arguments.

## Replay and Parallel Reality API

Create an execution with `POST /executions`, body `{"label":"Customer report"}`, then include its returned `id` as `execution_id` in each agent call. Only the owning agent may append calls; each execution supports up to 200 operations. Omitting `execution_id` creates a single-operation execution, preserving existing clients. Migration 002 preserves previous calls as separate executions without changing their signed event payloads.

`GET /executions/{id}/replay` returns ordered recorded events with `sequence`, `offset_ms`, `duration_ms`, a `snapshot` cutoff and a projected `frame`. Reuse `snapshot` on all subsequent requests to freeze the timeline while live approvals continue. Page events using `after` and `limit` (1–200); follow `next_cursor`. The frame is computed from the entire frozen timeline, independently of the event page. Seek using either `at_ms` or `at_sequence`, never both. Sequence seeking distinguishes events recorded within the same millisecond. Seeking backward reconstructs earlier state rather than reading the mutable current call state.

The frontend supports play/pause, previous/next event, a position slider and 0.5×–8× speed over recorded timings. Each seek requests a backend frame at the frozen snapshot. No tool is executed by replay. Offsets use recorded wall-clock timestamps, clamped monotonically if the clock moves backward; they include human waiting time and are not performance benchmarks.

`POST /executions/{id}/compare`, body `{"policy_version":2,"snapshot":123}`, compares observed requests against that policy using the same authorization engine as the live gateway. `snapshot` is optional. The response separates the effective decision from `policy_decision` before connector restrictions. A policy allowing deletion therefore still produces effective DENY. It also reports decision/rule changes, policy digests and unavailable/inconsistent arguments or unsupported recorded engines as INDETERMINATE. Malformed or unauthenticated evidence/policy records fail closed with 409.

The baseline is the **recorded authorization decision**, not whether a human eventually approved it. Comparison predicts no new agent behavior, performs no tool calls, grants no permissions and writes no records. It checks retained event HMACs and predecessor links; it cannot prove that no suffix was deleted without an external trusted checkpoint. New policy content is checked against authenticated creation digests. Legacy bootstrap policy v1 lacks that anchor and is explicitly labeled `legacy_bootstrap_unanchored`.

Reproduce the HTTP acceptance flow locally:

```powershell
python examples/history_flow.py
```

This developer example creates a separate fictional workspace and uses both locally provisioned personas. It verifies four operations, three changed decisions, unchanged SQL data during comparison, a frozen historical frame after later approval, and valid audit evidence. Repeated runs keep separate fictional workspaces; no existing policy is replaced.

## Operator interface

The interface uses native ES modules, HTML/CSS and a custom SVG graph, with no downloaded frontend runtime or remote fonts/assets. It is served by FastAPI at the same origin; no second development server or frontend build is needed. `web/app.js` handles API orchestration and views; `web/graph.js` handles graph geometry, pan/zoom, pointer/keyboard selection and dragging; `web/core.js` contains tested projections and derived metrics; `web/i18n.js` provides ES/EN content.

- **New execution** starts a real, deterministic four-step workflow. The backend provisions a fixed-scope agent identity without returning its credential to the browser. Every step calls the same gateway handler used by the public agent API, including policy, scope, argument, idempotency and rate checks. Operator routes cannot run arbitrary tools or resources. No model is used.
- **Live** reads backend events every three seconds while the tab is visible; workflow steps and approvals update the view immediately after their API responses. This is polling, not an SSE/WebSocket integration. Graph flow pulses follow observed event changes, not fabricated traffic or measured packet timing.
- **Graph** supports background pan, zoom, fit, node dragging, selection with Enter/Space and movement with arrow keys (Shift for larger steps). Narrow screens use a vertical layout. Tools group calls by type; selecting an older call displays its own outcome. Positions are temporary tab-local interaction state, not persisted diagram designs.
- **Inspector** exposes recorded decisions/rules, request commitments, sanitized individual events and persisted sandbox artifacts. Live approval/rejection/cancellation use protected backend endpoints. Historical views cannot approve an operation.
- **Compare policies** evaluates a stored version against observed calls and highlights effective outcomes on graph branches and a difference table. **Create version** is an explicit policy publication action: it makes that version active for subsequent real requests, as the dialog warns. Merely selecting a version for comparison does not activate it.
- **Verify evidence** calls the backend verifier and displays its actual result and limits. No absolute immutability is claimed.

Authenticated API responses and UI assets use `Cache-Control: no-store`. The UI has a same-origin CSP and escapes untrusted labels before HTML/SVG rendering. Operator secrets are not written to local/session storage or embedded into delivered source. The backend agent flow is deliberately separate from operator approval.

Frontend checks (Node 22+, zero npm dependencies):

```powershell
node --check web/app.js
node --check web/graph.js
node --check web/core.js
node --check web/i18n.js
node --test tests/frontend.test.mjs
```

32 backend cases and 8 frontend cases passed. Browser acceptance covered actual workflow, approval, artifacts, event inspection, replay/speed, policy creation/comparison, evidence, language switching, keyboard/node dragging, zoom and responsive checks at 1920/1440/1024/768/390/360 px. No console errors were observed in the checked flow. These browser checks used the real local app; they are not a committed Playwright runner. Docker/CI clean execution remains unverified.

Real captures: [desktop](docs/screenshots/aegis-desktop.jpg), [mobile](docs/screenshots/aegis-mobile.jpg), [policy comparison](docs/screenshots/aegis-comparison.jpg).

## Security laboratory

Open **Security laboratory** in the application navigation, then **Run defensive suite**. Reports are persisted, scoped to the operator workspace, and available in the history selector with per-check expected/observed values and sanitized evidence. The last browser acceptance run returned **14 PASS / 0 FAIL**; this is an observed result, not a guarantee for future runs.

The suite covers authorized positive controls, untrusted instruction text, an over-permissive policy, default denial, role separation, argument/resource restrictions, cross-workspace attempts, idempotency, concurrent approval/reuse, pending argument tampering, an expired-deadline fixture, request limits, a controlled connector failure, and retained audit-record tampering.

Each scenario uses a separate fictional SQLite store below ignored `var/laboratory/<run-id>/<case-id>/`. It invokes the **same shared gateway services** as the HTTP API and workflow, not a separate simulated policy implementation. Parent policies, principals, operations and artifacts are preserved; only report metadata and its authenticated audit digest are added to the parent store. The API accepts an empty JSON object and rejects arbitrary targets or scenario/code parameters. No network destinations, SQL strings, filesystem paths or shell commands are accepted.

The laboratory does not call an AI model, detect prompt injection semantically, test bearer-token middleware, or certify complete OWASP coverage. The injected connector failure and expired deadline are explicitly controlled fixtures. API authentication is covered by separate integration tests. An intentional audit tamper case passes only when the retained child chain becomes invalid; the parent report remains independently digest-authenticated. There is still no external trusted checkpoint or absolute immutability.

`POST /laboratory/runs` launches the bounded suite; `GET /laboratory/runs` lists the latest reports; `GET /laboratory/runs/{id}` reads and authenticates one report. All require a human identity and enforce workspace scope. Limits: three runs per workspace per rolling minute and one active reservation for up to five minutes. An uncleanly interrupted reservation is reported as interrupted after that interval, never as a passed suite. Sandbox files are retained for investigation; automatic retention/cleanup is not implemented.

Schema migration 003 adds report storage and preserves the existing data and evidence. A pre-migration local backup was retained at ignored `var/backups/before-laboratory.db`.

`ConnectorUnavailable` is now a typed failure boundary: a SQL savepoint rolls back partial connector writes, then records `failed` and `tool.failed` while preserving authorization history. Replay and the frontend understand this state. Idempotent retries return the original failed operation; there is no automatic re-execution. This rollback guarantee applies to local SQL effects, not hypothetical external side effects. Unexpected exceptions retain their existing transaction-abort behavior.

Current automated checks: **38 pytest cases and 10 Node cases passed**, with the existing TestClient/httpx deprecation warning. The suite itself ran successfully through the real browser UI, including expanded approval-race evidence, historical report rendering, both languages and six responsive sizes. No console errors were observed in that checked flow. No new dependencies were installed. Docker remains untested.

[Real laboratory capture](docs/screenshots/aegis-laboratory.jpg) · [Mobile laboratory capture](docs/screenshots/aegis-laboratory-mobile.jpg).

## MCP integration

**Endpoint:** `http://127.0.0.1:4322/mcp/` (the trailing slash is canonical). Implementation uses the official **Python SDK 2.3.0**, Streamable HTTP, stateless request handling and JSON responses. Interoperability was tested with the SDK HTTP client using **2026-07-28** and its **2025-11-25 legacy handshake mode**. Other SDK-advertised revisions and third-party hosts are not independently certified here.

Authentication is the existing **agent bearer token**, checked on every HTTP request. An operator token is rejected at the MCP boundary. This local pre-provisioned mode is not a complete OAuth 2.1 authorization/discovery deployment; clients must support manually configured Authorization headers. `clientInfo`, JSON-RPC IDs, tool arguments and metadata cannot select identity or workspace. The server-owned HTTP scope carries the authenticated principal; direct in-memory SDK invocation without that scope cannot execute effects.

Exposed tools:

| Tool | Actual behavior |
|---|---|
| `aegis.begin_execution` | Create an agent-owned group through the shared execution service |
| `customer.read` | Read the fictional customer after gateway authorization |
| `report.create` | Persist a policy-controlled sandbox report |
| `mail.prepare` | Request a draft, normally pending separate human approval; never send email |
| `resource.delete` | Exercise denial; destructive connector remains disabled |
| `aegis.operation_status` | Read this agent's own operation state, without granting approval |

Each tool accepts a `request` object. Business tools use the same key/resource/arguments/execution_id fields as the REST gateway, without a client-supplied tool selector:

```json
{"request":{"key":"report-001","resource":"customer-001","arguments":{"text":"Fictional customer report"},"execution_id":"<id returned by aegis.begin_execution>"}}
```

The four business tools call `submit_call`; there is no alternative execution path. Their structured/text results report the actual decision, rule, state, execution group, and `execution_performed`. DENY/failed outcomes set MCP `isError`; REQUIRE_APPROVAL returns `waiting` and `execution_performed: false`, not a successful effect. No approval, policy-publication, shell, SQL, file or network-URL tool is exposed. Execution creation and operation status are internal control-plane methods with role/ownership checks, not extra business connectors. Discovery is not permission to execute a listed tool.

Human approval remains in the protected REST/UI path. The agent can poll `aegis.operation_status` with `{"request":{"call_id":"<id>"}}`, or repeat the original stable key after an operator decision. Existing idempotency, latest-policy approval checks, rollback and concurrency rules apply. MCP-created operations appear in the same graph, replay, comparison and evidence endpoints. New policy decisions record `transport: mcp`, protocol version and a keyed RPC-ID commitment, without raw arguments/tokens. Idempotent retries preserve the original operation/evidence; this is not a complete audit of every protocol envelope or authentication failure.

Boundary controls: loopback Host and explicit local Origin allowlists, mandatory SDK header/body consistency checks, 64 KiB request bodies, strict argument validation with sanitized error values, and 120 authenticated MCP envelopes per agent per rolling minute per process. The envelope quota resets on restart and is not distributed; the shared SQL limit of 30 new business operations per agent/minute remains authoritative across REST/MCP. This does not provide public-host abuse protection or identity lifecycle management.

Run the real TCP example, which reads **only an agent credential**, leaves approval to the operator, and prints no secrets:

```powershell
.\.venv\Scripts\python.exe examples/mcp_flow.py
```

`var/agent-access.json` is generated by bootstrap alongside the operator-only access file. The existing installation received that additional ignored file without replacing credentials. Keep these files private; actual agent integrations should receive only their own token, not the developer's combined access file or operator identity.

`GET /integrations/mcp` (operator only) describes the actual endpoint, transport and SDK-advertised versions. The integration does not implement an upstream MCP proxy, arbitrary external MCP servers, stdio, old HTTP+SSE, OAuth discovery, AI models, sampling, subscriptions or MCP-native human elicitation. The AEGIS approval state is an application workflow result.

Validation: **53 pytest + 10 Node cases passed** in the clean AEGIS environment; `pip check` reports no conflicts. Full official-client flows traversed ASGI HTTP, including both protocol eras, human approval, idempotency, audit verification, replay and policy comparison without effects. Negative tests cover roles, separate agents/workspaces, concurrent retries, header mismatch, unsupported methods/versions, bad Origin/Host, invalid/batched/oversized messages, quotas and non-reflection of invalid secret markers. A real loopback TCP run also discovered six tools, executed read/report, returned pending draft and denied deletion, all recorded in the local workspace. No MCP Inspector/Claude/IDE-specific interoperability or remote/Docker deployment is claimed.

Official references: [current protocol](https://modelcontextprotocol.io/specification/2026-07-28), [HTTP binding](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http), [SDK ASGI integration](https://py.sdk.modelcontextprotocol.io/run/asgi/), [legacy-client support](https://py.sdk.modelcontextprotocol.io/run/legacy-clients/), [authorization scope](https://py.sdk.modelcontextprotocol.io/run/authorization/).

## Containers and CI

`docker compose up --build -d`, then `docker compose exec gateway python bootstrap.py`. The container runs as a non-root user with dropped capabilities, and the host port is bound to loopback. Credentials stay inside its persistent named volume. **Container build/run has not been validated: Docker is unavailable in the current environment.** Do not run this alongside the native server on the same port.

The included `.github/workflows/checks.yml` is prepared for this directory becoming an independent repository. In the portfolio repository, the root `.github/workflows/aegis.yml` runs the checks from `proyectos/AEGIS`. The application and portfolio have not been deployed.

## Portfolio presentation

AEGIS is featured in Celso Romero's current portfolio with a real application capture, implemented technologies, engineering decisions and explicit local scope. The source is packaged under `proyectos/AEGIS` in the portfolio repository; the original development directory is preserved. Local visitors can open `http://127.0.0.1:4322/app/` after starting the server and authenticate with their operator file. External visitors receive a source/documentation link, not a nonfunctional public demo button. No credential is embedded in the page or source package.

## Security boundary and remaining work

Read [CONTEXTO_COMPLETO.md](CONTEXTO_COMPLETO.md) for the threat model, research, precise test results and next phases. SQLite is appropriate for this single-host transactional baseline; PostgreSQL, production identity management, distributed concurrency, external connectors, OpenTelemetry, signed checkpoints are **not yet implemented**. No performance benchmark, enterprise readiness, complete OWASP compliance or absolute immutability is claimed.

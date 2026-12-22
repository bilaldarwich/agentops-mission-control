# Mission Control — Agent Operations Center

**Portfolio project by Bilal Darwich** · [GitHub](https://github.com/bilaldarwich) · [LinkedIn](https://www.linkedin.com/in/bilaldarwich/)

A runnable full-stack reference application for building, coordinating and operating bounded AI workflows. It combines agent configuration, durable execution, an optional reviewer handoff, human approval, tool permissions, usage reporting, scheduling, and an internal results archive in a single operator interface.

> This is an independent portfolio application, not a release of my private agent ecosystem. The offline demo operates on synthetic, operator-supplied evidence. It performs real database-backed execution, but does not simulate paid model calls, real infrastructure probes, or production traffic.

![Operations overview](docs/screenshots/overview.png)

## Quick start

**Docker Desktop (Mac, Windows, Linux):**
```sh
docker compose up --build
```

Open **http://127.0.0.1:8080**. The first startup creates three offline agents and queues three example workflows. No API key is required. Docker binds to localhost and preserves data in a named volume.

**Without Docker** (Python 3.12+, Node.js 24 recommended):
```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cd frontend && npm ci && npm run build && cd ..
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
Open http://127.0.0.1:8000. For PowerShell activation, use `.venv\Scripts\Activate.ps1`.

## Walkthrough for reviewers (2–3 minutes)

1. The overview displays actual stored agent and execution counts, reported tokens, and the current approval queue.
2. Open the pending **Release review**. See an evidence extraction, the Sentinel-to-Relay handoff, and the explicit archive approval gate.
3. Approve it. The worker atomically saves the result once; the **Archive** page now contains the persisted note. Rejecting a request instead prevents any write.
4. Create your own agent, select a provider and allowed tools, and run a workload using supplied text. Inspect its output and event trace.
5. Create a recurring schedule. Pause it, resume it, or remove it. The scheduler enqueues real runs.
6. Inspect the model provider and tool registry in Settings. Open the interactive FastAPI API documentation.

## Architecture

```mermaid
flowchart LR
    UI["React + TypeScript operator UI"] --> API["FastAPI REST API"]
    API --> DB[("SQLite / optional PostgreSQL")]
    DB --> W["Durable single worker"]
    W --> TOOLS["Scoped read tools / optional MCP"]
    TOOLS --> P["Offline / OpenAI / Ollama"]
    P --> R["Optional second-agent review"]
    R --> G{"Archive requested?"}
    G -->|No| DB
    G -->|Yes| A["Await human decision"]
    A -->|Approved| N["Atomic archive write"]
    A -->|Rejected| DB
    N --> DB
```

| Layer | Implementation |
| --- | --- |
| Frontend | React, TypeScript, Vite, responsive layout, polling, real inputs |
| API | FastAPI, Pydantic validation, OpenAPI docs |
| Orchestration | Explicit state transitions, durable queue, scheduled runs, reviewer handoff |
| Model adapters | Offline deterministic mode, OpenAI Responses API, Ollama chat API |
| Tool integration | Fixed read-tool registry; optional MCP stdio transport |
| Persistence | SQLite by default; optional PostgreSQL configuration |
| Safety | Tool allowlists, server-side approval, atomic writes, bounded input, operator bearer token |
| Delivery | Docker Compose, GitHub Actions, automated backend and browser tests |

## Enable a real model

Copy `.env.example` to `.env` and configure the desired provider before restarting the Docker service. The non-Docker command uses ordinary exported environment variables instead.

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | Server-side secret, never commit it |
| `OPENAI_MODEL` | Model ID available to your account |
| `OPENAI_INPUT_USD_PER_MTOK` / `OPENAI_OUTPUT_USD_PER_MTOK` | Optional rates per million tokens |
| `OLLAMA_BASE_URL` / `OLLAMA_MODEL` | Reachable local Ollama server and installed model |
| `TOOL_TRANSPORT=mcp` | Run read-only tools through a local MCP stdio subprocess |
| `MISSION_CONTROL_TOKEN` | Optional operator Bearer token |
| `SEED_DEMO=false` | Start without seeded examples on a fresh database |

Pick the configured provider in the agent editor. In Docker Desktop, a host-based Ollama server may be reachable at `http://host.docker.internal:11434`; ensure the Ollama network configuration allows only intended clients. Ollama runs outside this container; it is not installed or downloaded automatically.

OpenAI calls use the [Responses API](https://platform.openai.com/docs/api-reference/responses/create) and returned usage counts; Ollama uses its [chat API](https://docs.ollama.com/api/chat). Prices are estimates using configured rates, not a billing reconciliation. No rate is fabricated. Offline runs report zero model tokens; local inference cost excludes hardware/electricity. Failed or canceled upstream calls may incur unrecorded usage.

To use the standalone MCP server with a compatible client, configure its stdio command as `python -m backend.mcp_server` from the project root. It exposes only the three read-only input tools. The archive write is deliberately not an MCP tool.

## Database & tests

SQLite stores records in `data/mission-control.db` locally. Optional PostgreSQL configuration:
```sh
docker compose -f compose.yaml -f compose.postgres.yaml up --build
```
Use a strong URL-compatible database password for any non-local environment. Do not delete volumes unless you intend to erase data.

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
cd frontend && npm ci && npm run build && cd ..
python -m playwright install chromium
python tests/browser_smoke.py
```

See [Architecture and flow](docs/ARCHITECTURE.md), [Security model](docs/SECURITY.md), and [Verification](docs/VERIFICATION.md).

## Scope and limitations

This is a functional reference implementation, not an enterprise production platform. The worker deliberately runs in one process; scaling would require lease-based distributed queue ownership and operational controls. No multi-tenant RBAC, SSO, distributed tracing, external production actions, or autonomous web browsing. The reviewer is a second model call on the draft, not a guarantee of factual correctness. The demo's health review classifies supplied text, not live services. Configuration is server-side and deployment-specific. Real-account model calls, PostgreSQL, and Docker deployment are not claimed as tested in the development environment. Provider requests have bounded timeouts but may continue after an operator cancels a run.

All portfolio examples and screenshots use non-confidential sample inputs. No private project source, customer data, personal infrastructure or API keys are included.

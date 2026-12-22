# Architecture notes

## Execution state machine

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    running --> succeeded: read-only
    running --> awaiting_approval: archive requested
    awaiting_approval --> queued_publish: approved
    awaiting_approval --> cancelled: rejected
    queued_publish --> running_publish
    running_publish --> succeeded: atomic archive
    running --> failed: provider error / restart
    running_publish --> failed: permission revoked / restart
    queued --> cancelled
    running --> cancelled
    queued_publish --> cancelled
    running_publish --> cancelled
```

- The API validates the selected workflow and agent permissions when a run is queued.
- The single worker rechecks permissions, claims a queued run with a conditional update, invokes an allowlisted read tool on bounded input and calls the selected adapter.
- Optional reviewer receives the first output; the model output remains data and cannot change the permitted tool set.
- When archive is requested, result and approval are saved in one transaction. A human decision changes state, never by interpreting LLM text.
- The worker rechecks agent permission and approval at write time. The note and success transition are committed together, with a unique run ID.
- Request keys prevent duplicate workflow creation when the same key and payload are sent twice. A conflicting payload is rejected.
- Recurring schedules enqueue at most one run per due time, with missed intervals coalesced. Disabling an agent or revoking permissions pauses a schedule at its next due tick.
- Restart recovery marks interrupted runs as failed instead of blindly repeating a potentially paid call. A retry creates a new run and requires fresh approval where applicable.

## API reference

Interactive OpenAPI is available at `/docs` on the running app.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | /api/health | Database health |
| GET | /api/config | Providers, workflows and permission registry |
| GET | /api/overview | Agents, latest runs, usage, approvals, archive and schedules |
| POST | /api/agents | Register an agent |
| PUT | /api/agents/{id} | Update an agent |
| POST | /api/runs | Queue a run |
| GET | /api/runs/{id} | Inspect run, events, approval and note |
| POST | /api/runs/{id}/cancel | Cancel non-terminal execution |
| POST | /api/runs/{id}/retry | Retry failed/cancelled execution as a fresh run |
| POST | /api/approvals/{id}/decision | Approve or reject archive write |
| POST | /api/schedules | Configure an interval |
| PATCH | /api/schedules/{id} | Pause/resume |
| DELETE | /api/schedules/{id} | Remove schedule |

## Tradeoffs
- Local-first SQLite, one worker, simple polling, bounded dashboard history; no external queue required for a demonstration.
- PostgreSQL is an optional adapter, not a distributed orchestration guarantee.
- Model providers take only bounded input and receive no tool execution privileges. A separate fixed MCP subprocess can be selected for read tools.
- Current workflow definitions are explicit and intentionally limited; a future version could add typed workflow DAGs, distributed execution, durable per-stage metering and evaluation datasets.

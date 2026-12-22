# Release verification

Verified in the development environment on 22 December 2026 using a fresh SQLite database and test data.

| Check | Result |
| --- | --- |
| TypeScript type check and production Vite build | Passed |
| Python unittest suite | 15 passed |
| Real MCP stdio client/server tool round-trip | Passed |
| Approval and archive exactly-once, rejection and permission revocation | Passed |
| Request idempotency, cancellation/retry, restart recovery, schedule pause | Passed |
| Provider response/usage parsing | Passed using mock HTTP responses |
| Operator token and cross-origin mutation checks | Passed |
| Chromium browser acceptance | Passed against the built application |
| Browser workflow approval, archive, create agent, launch execution, create/pause schedule | Passed |
| Mobile navigation and horizontal overflow assertion | Passed |
| Real OpenAI/Ollama account or local model inference | Not run; requires configured models |
| Docker and PostgreSQL runtime | Not run in current environment; configuration included |
| GitHub Actions | Workflow included; not yet run on GitHub |

The screenshot is captured directly from the running application. Example runs were actually executed by the offline deterministic adapter; model usage shows zero because no paid model was invoked. The UI is not a mock-up.

The browser and backend tests can be rerun using the commands in the main README. Tests do not require provider credentials. The frontend build emits a benign bundler warning about the `use client` directive in an icon-library dependency, but completes successfully. The MCP SDK emits a dependency warning about a forward annotation; the actual tool round-trip succeeds.

No claim is made about performance under production load, security certification, provider billing accuracy, uptime, or multi-tenant deployment.

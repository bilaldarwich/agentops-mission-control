# Security model and operational boundaries

- **Secrets:** provider keys and configured token are read from environment variables. Do not upload the actual .env, credentials, database, private logs or production files. Operator token entered in the browser is held in memory.
- **Authorization:** fixed agent tool allowlist; validate at enqueue, at execution and before writes. Only a human operator may approve the archive action. Prompts cannot grant permissions.
- **Input:** bounded API request fields, named workflows, parameterized database operations, and text rendered as text. The API rejects unexpected browser mutation origins. MCP server accepts only input text through a fixed executable, no shell or arbitrary URL selection.
- **Model data:** instructions ask providers to treat supplied evidence as data. This is defense in depth, not a proof against arbitrary prompt injection. The key control is that model responses are never executed as commands or used as authorizations.
- **Deployment:** local-only by default. Before any remote exposure, require authenticated TLS reverse proxy, strong credentials, restricted network access, request rate limiting, audit retention, and secret management. Configure proxy origin handling appropriately; this version isn't a public multi-user service.
- **Logs:** run content and outputs are stored in the database; never use sensitive input for a public demo. Model errors shown to the operator exclude response bodies/secrets. The trace is operational history, not tamper-evident compliance logging.
- **Availability:** single-worker design; do not run multiple uvicorn workers. Cancellation stops persistence/side effects when it wins the state transition, not necessarily the external model request. Back up persistent volumes.
- **Dependencies:** versioned core dependencies and frontend lockfile, not a complete supply-chain audit. Verify deployment-specific vulnerabilities and pin container digests for production.

Report issues through GitHub after publication. Do not include credentials or private data in reports.

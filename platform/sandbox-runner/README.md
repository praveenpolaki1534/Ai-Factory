# sandbox-runner

Internal service that will create, run, limit and destroy sandbox containers. It is the only platform component with Docker API access (ADR-005; spec in [08](../../docs/AI_FACTORY/08_EXECUTION_ENGINE.md), hardening in [09](../../docs/AI_FACTORY/09_SECURITY_ARCHITECTURE.md)).

**P0 status:** liveness only (`GET /healthz`, which reports the configured runtime). Sandbox lifecycle, exec, log streaming, HMAC-signed requests and the reaper arrive with the Sandbox MVP (P3, E3.7). The Docker socket is not mounted until then.

Implemented safety rule: `AIFP_SANDBOX_RUNTIME=runc` is refused unless `AIFP_ENV` is `local` or `ci`. The default is `runsc` (gVisor).

```bash
uv sync
uv run uvicorn sandbox_runner.app:app --port 8100
uv run pytest && uv run ruff check . && uv run mypy
```

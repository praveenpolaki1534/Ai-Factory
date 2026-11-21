# sandbox-runner

Internal service that creates, runs, limits and destroys sandbox containers. It is the only platform component with Docker access (ADR-005; spec in [08 Part C](../../docs/AI_FACTORY/08_EXECUTION_ENGINE.md), hardening in [09 SC-28](../../docs/AI_FACTORY/09_SECURITY_ARCHITECTURE.md)). It never receives platform secrets.

## What it does

| Module | Purpose |
|---|---|
| `app.py` | The `/v1` API: sandboxes, execs, services, probes, databases. `/healthz` is the only open route |
| `auth.py` | Signed requests (09 SC-18): key id, timestamp, nonce, HMAC-SHA256 |
| `spec.py` | Request validation and the hardened `docker run` arguments |
| `manager.py` | Lifecycle, process-group execs with timeouts, services, database sidecars, limits, the reaper |
| `engine.py` | The Docker command line, driven with argument arrays (never a shell) |

Every sandbox runs as uid 10001 with a read-only root filesystem, no capabilities, `no-new-privileges`, no network, and CPU, memory and PID limits. Requests can lower the limits, never raise them.

## Settings (`AIFP_*`)

| Key | Meaning |
|---|---|
| `SANDBOX_RUNNER_KEYS` | `<key id>:<secret of 32+ characters>[,…]`. Without keys every `/v1` request is refused |
| `WORKSPACE_VOLUME` or `WORKSPACE_ROOT` | Where project workspaces live: a Docker volume (mounted by subpath) or a host directory |
| `SANDBOX_RUNTIME` | `runsc` (gVisor, the default) or `runc`, which is refused unless `AIFP_ENV` is `local` or `ci` |
| `SANDBOX_IMAGES` | Image key → reference (see `../sandbox-images`) |
| `SANDBOX_MAX_*` | Caps per sandbox and per host |
| `SANDBOX_RUNNER_ID` | This runner's name on its engine, stable across restarts and unique among runners sharing it. Containers are labelled with it and the process's boot id; a restarted runner removes what its earlier process left running. Unset: only expired or stopped containers are reaped |
| `EGRESS_NETWORK`, `EGRESS_PROXY_URL` | The egress proxy's internal network and URL. Without the network, commands cannot ask for egress |
| `DATABASE_IMAGES`, `DATABASE_MEMORY_MB`, `DATABASE_CPUS` | The PostgreSQL sidecar's image (`postgres:16-alpine`) and limits |

## Run and test

```bash
uv sync
uv run uvicorn sandbox_runner.app:app --port 8100
uv run pytest && uv run ruff check . && uv run mypy
uv run pytest -m docker        # needs a Docker engine and aifp/sbx-python312:latest
                               # (docker build -t aifp/sbx-python312:latest ../sandbox-images/python312)
```

The `docker` tests check the hardening on a real container, egress through the real Squid image (`ubuntu/squid:6.6-24.04_beta`, needs Internet access), and the PostgreSQL sidecar (`postgres:16-alpine`). They are skipped where Docker or the images are unavailable.

## Not built yet

Sidecars other than PostgreSQL, the shared project network, log streaming, resource-based admission and previews. gVisor (`runsc`) has not been tried; the Docker tests run with `runc`.

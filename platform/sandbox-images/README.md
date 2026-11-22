# Sandbox images

Base images that run untrusted project code inside sandboxes (03 §6, [08 §C4](../../docs/AI_FACTORY/08_EXECUTION_ENGINE.md), [12 §5](../../docs/AI_FACTORY/12_DEPLOYMENT_ARCHITECTURE.md)).

| Image | Directory | Used by |
|---|---|---|
| `aifp/sbx-python312` | `python312/` | FastAPI adapter gates and agent `exec.*` |
| `aifp/sbx-node22` | `node22/` | React, Next.js, Express and NestJS (adapters arrive in P4) |
| `aifp/sbx-jdk21` | `jdk21/` | Spring Boot sources with Maven (P5 slice 12); its `mvn` gives Maven the sandbox's proxy |
| `aifp/sbx-scanners` | `scanners/` | Semgrep and gitleaks for the `security` gate (G-21): pinned versions, the platform's own Semgrep rules inside the image (`scanners/semgrep-rules`, Python and JavaScript/TypeScript), no network at run time. Optional: the gate runs them only when the backend names the image (`AIFP_SECURITY_SCANNER_IMAGE=scanners`) and the runner lists it. Build: `docker build -t aifp/sbx-scanners:latest platform/sandbox-images/scanners` |
| `aifp/parser` | `parser/` | Parsing untrusted PDF, DOCX and XLSX documents (09 SC-26, P10 slice 15; `AIFP_DOCUMENT_PARSER=sandbox`). Built with the backend as its context: `docker build -f platform/sandbox-images/parser/Dockerfile -t aifp/parser:latest platform/backend` |

Every image:

- runs as the non-root user `aif` (uid 10001) and works with a read-only root filesystem, a tmpfs `/tmp` and `HOME=/tmp/home` (09 SC-28);
- ships `setsid` and `timeout` (the runner gives each command its own process group and time limit) and `curl` (health probes run inside the sandbox);
- never contains platform secrets or a Docker socket.

Build locally:

```bash
docker build -t aifp/sbx-python312:latest platform/sandbox-images/python312
docker build -t aifp/sbx-node22:latest platform/sandbox-images/node22
```

The sandbox-runner maps image keys to references with `AIFP_SANDBOX_IMAGES` (default: the two `:latest` tags above). Production pins digests in the release manifest. `php83-composer`, `php74-legacy`, `dotnet8`, `jdk21` and `polyglot` follow in P7 (E7.8).

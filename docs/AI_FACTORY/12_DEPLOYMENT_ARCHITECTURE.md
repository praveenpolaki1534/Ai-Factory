# 12 — Deployment Architecture

> **Status:** Approved baseline for Phase 0–1 · **Owner:** DevOps Architect (platform/DevOps track) · **Last updated:** 2026-11-03
> **Normative for** deployment topology, network layout, host setup, configuration keys, backups and CI/CD of the platform. Security values (container flags, proxy allowlist, key handling) come from [09](09_SECURITY_ARCHITECTURE.md) and are restated here only as configuration.
> Sandbox-runner endpoints and sandbox/preview lifecycle: [08](08_EXECUTION_ENGINE.md). Schema: [05](05_DATABASE_DESIGN.md).

---

## 1. Goals

1. **Cheap to run.** v1 runs on Docker Compose across one or two VMs with PostgreSQL as the only stateful service (ADR-003).
2. **Same shape everywhere.** Local dev, CI, staging and production use the same images, compose files (profiles), networks and isolation model. Only the sandbox runtime (`runc` locally vs `runsc`) and TLS differ.
3. **Isolation by topology.** Untrusted code runs on a sandbox host that can reach nothing but allowlisted registries through a proxy (G2 in 09).
4. **Recoverable.** RPO 15 min / RTO 4 h for v1, with tested restores.
5. **Clear path to scale** (Kubernetes + gVisor) without re-architecting (03 §14).

## 2. Environments

| | Local dev | CI | Staging | Production (v1) |
|---|---|---|---|---|
| Purpose | Feature development | PR validation, e2e | Release candidate validation, nightly evals, ZAP | Customers |
| Topology | Single host (laptop) | Single GitHub-hosted runner | Single VM (§3.1) | Split: control VM + sandbox VM (§3.2) |
| Sandbox runtime | `runc` (UI banner "reduced isolation") | `runc` (+ optional `runsc` job) | `runsc` | `runsc` |
| Disk quotas | Soft (polling) | Soft | XFS project quota | XFS project quota |
| PostgreSQL | Container (`pgvector/pgvector:pg16`) | Service container | Container | Container on control VM **or** managed PostgreSQL 16 with pgvector |
| Object store | Local FS (`AIFP_OBJECT_STORE=local`) or MinIO | Local FS | MinIO | S3-compatible (S3/R2/MinIO) |
| LLM providers | `replay` by default; real keys optional | `replay` only | Real keys, low budgets | Real keys |
| Domains | `localhost:5173`, `*.preview.localhost:8200` | same | `staging.<app-domain>`, `*.staging.<preview-domain>` | `<app-domain>`, `*.<preview-domain>` |
| TLS | none | none | Caddy (Let's Encrypt) | Caddy (Let's Encrypt) |
| Data | Fixtures | Fixtures | Synthetic + internal | Customer |

`AIFP_ENV` ∈ `local | ci | staging | production` drives safety checks. For example, `api` refuses to start in `staging`/`production` with `AIFP_SANDBOX_RUNTIME=runc`, with a shared app/preview registrable domain (SC-34), with `AIFP_COOKIE_SECURE=false`, or with `AIFP_LLM_PROVIDER_MODE` other than `live`.

## 3. Topologies

### 3.1 Single host (local dev, CI, staging)

```
                       ┌──────────────────────────── single host ────────────────────────────────────┐
 Browser ── :5173 ───▶ │ web ─┐                                                                       │
         ── :8000 ───▶ │ api ─┼── control ── postgres · minio · worker · sandbox-runner                │
         ── :8200 ───▶ │ preview-gateway ── sandbox_internal ── sandbox-runner · egress-proxy          │
                       │        └── (joins aifp-sbx-<project> on demand) ── sandbox containers          │
                       │ egress-proxy ── egress ──▶ internet (allowlisted registries / git hosts only) │
                       │ volumes: pgdata · minio-data · aifp-workspaces                               │
                       └──────────────────────────────────────────────────────────────────────────────┘
 Staging adds Caddy on :443 for the app domain and the preview wildcard, and switches sandboxes to runsc.
```

### 3.2 Production v1 (split)

```
 Internet
   │ 443 app domain                                        │ 443 *.PREVIEW_DOMAIN
   ▼                                                       ▼
┌──────────── control VM (private 10.0.1.10) ─────────┐   ┌──────────── sandbox VM (private 10.0.1.20) ─────────────┐
│ caddy (app TLS) ─▶ web (nginx static) · api ×2       │   │ caddy-preview (wildcard TLS, DNS-01) ─▶ preview-gateway  │
│ worker ×N                                            │   │ sandbox-runner (:8100 TLS + HMAC, firewall: 10.0.1.10)   │
│ postgres (or managed PG) · migrate (one-off)         │   │ egress-proxy (squid) ──▶ allowlisted internet            │
│ NFS client: aifp-workspaces ◀── NFSv4.2 ─────────────┼───┤ NFS server: /srv/aifp/workspaces (XFS, pquota)          │
│ object store client ──▶ S3-compatible bucket         │   │ docker + runsc · sandbox containers (per-project nets)   │
└──────────────────────────────────────────────────────┘   └───────────────────────────────────────────────────────────┘
```

- **Workspaces live on the sandbox VM** (local NVMe, XFS with project quotas). The control VM mounts them over NFSv4.2 on the private network. This is the "shared via NFS/bind in v1" option from 03 §9. The move to the sandbox-runner file API happens at v1.5 (03 §14).
- **Two public entry points on two hosts**: the app domain terminates on the control VM, and the preview domain terminates on the sandbox VM. A compromised preview path never shares a host with the database.
- `worker` → `sandbox-runner` crosses hosts: TLS (internal CA) + HMAC (SC-18). The sandbox VM firewall allows `:8100` and `:2049` from `10.0.1.10` only.

## 4. Networks

| Network | Driver / flags | Members | Purpose |
|---|---|---|---|
| `edge` | bridge | `web`, `api`, `preview-gateway`, (`caddy` in staging/prod) | Publish ports / TLS ingress |
| `control` | bridge | `api`, `worker`, `postgres`, `minio`, `migrate`, `sandbox-runner`, `web` | Control-plane traffic. **Never** joined by `preview-gateway`, `egress-proxy` or sandboxes |
| `sandbox_internal` | bridge, `internal: true` | `sandbox-runner`, `preview-gateway`, `egress-proxy` | Sandbox-host management plane: gateway route lookups to the runner (08 D3), proxy health checks. No internet |
| `egress` | bridge | `egress-proxy` only | The proxy's outbound path to the internet |
| `aifp-sbx-<project_id>` | bridge, `internal: true`, created on demand by `sandbox-runner` | Project sandboxes; `preview-gateway` while a preview is active; `egress-proxy` during install/import steps | Per-project isolation (SC-11) |

Daemon address pools (sandbox hosts) keep dynamic networks in a dedicated range that the host firewall can target:

```json
"default-address-pools": [
  { "base": "172.20.0.0/16", "size": 24 },
  { "base": "10.240.0.0/12", "size": 26 }
]
```
Compose networks take addresses from the first pool. Per-project networks (`/26` = 64 addresses) take from the second pool, which allows about 16k concurrent project networks.

## 5. Services and Docker Compose

### 5.1 Service specification

| Service | Image | Command | Ports (dev) | Healthcheck | Volumes | Notes |
|---|---|---|---|---|---|---|
| `postgres` | `pgvector/pgvector:pg16` (pin digest) | default | `127.0.0.1:5432` | `pg_isready` | `pgdata` | Init script creates roles `aifp_owner`, `aifp_app`, `aifp_readonly` (SC-09) |
| `minio` | `minio/minio` (pin digest) | `server /data --console-address :9001` | `127.0.0.1:9000/9001` | `/minio/health/live` | `minio-data` | Dev/staging only when not using cloud S3 |
| `migrate` | `aifp-backend` | `alembic upgrade head` | — | exit code | — | One-off; runs as `aifp_owner`; `seed` waits for completion |
| `seed` | `aifp-backend` | `python -m aifp.manage seed` | — | exit code | — | One-off after `migrate`; runs as `aifp_system`; inserts missing registry/routing rows only (05 §8); api/worker wait for completion |
| `api` | `aifp-backend` | `uvicorn aifp.main_api:create_app --factory --host 0.0.0.0 --port 8000 --proxy-headers` | `127.0.0.1:8000` | `GET /readyz` (13 §1.13) | — | Stateless; 2 replicas in prod |
| `worker` | `aifp-backend` | `python -m aifp.main_worker` | — | `aifp-worker healthcheck` (heartbeat age < 30 s) | `aifp-workspaces` | `stop_grace_period: 90s` |
| `sandbox-runner` | `aifp-sandbox-runner` | `uvicorn sandbox_runner.app:app --port 8100` | not published | `GET /healthz` | `docker.sock`, `aifp-workspaces`, quota helper socket | Only container with the Docker socket |
| `preview-gateway` | `aifp-preview-gateway` | `node dist/server.js` | `127.0.0.1:8200` | `GET /healthz` | — | Joins project networks on demand (via runner) |
| `egress-proxy` | `aifp-egress-proxy` (Squid on a minimal base, pin digest) | `squid -N -f /etc/squid/squid.conf` | not published | `squidclient mgr:info` | `squid.conf` (ro) | §6 |
| `web` | dev: `node:22-bookworm-slim` running Vite; prod: `aifp-web` (nginx static) | dev: `npm run dev -- --host` | `127.0.0.1:5173` | `GET /` | dev: source bind | Prod serves SPA and reverse-proxies `/api` to `api` |
| `caddy` (staging/prod) | `aifp-caddy` (xcaddy build with a DNS provider module) | `caddy run` | `:80`, `:443` | admin API | `caddy-data` | §7 |

Image naming: `ghcr.io/<owner>/aifp-<service>:<version>`. Every deployed reference is pinned by digest in `platform/deploy/release-manifest.json` (§13).

### 5.2 `platform/deploy/docker-compose.dev.yml` (reference)

```yaml
name: aifp

x-backend-env: &backend-env
  AIFP_ENV: local
  AIFP_LOG_FORMAT: console
  AIFP_DATABASE_URL: postgresql+asyncpg://aifp_app:aifp_app_dev@postgres:5432/aifp
  AIFP_DATABASE_MIGRATION_URL: postgresql+asyncpg://aifp_owner:aifp_owner_dev@postgres:5432/aifp
  AIFP_APP_BASE_URL: http://localhost:5173
  AIFP_OBJECT_STORE: s3
  AIFP_S3_ENDPOINT: http://minio:9000
  AIFP_S3_BUCKET: aifp-dev
  AIFP_S3_ACCESS_KEY_ID: aifp
  AIFP_S3_SECRET_ACCESS_KEY: aifp-dev-secret
  AIFP_WORKSPACE_ROOT: /srv/aifp/workspaces
  AIFP_SANDBOX_RUNNER_URL: http://sandbox-runner:8100
  AIFP_SANDBOX_RUNTIME: runc
  AIFP_PREVIEW_DOMAIN: preview.localhost:8200
  AIFP_PREVIEW_SCHEME: http
  AIFP_LLM_PROVIDER_MODE: replay
  AIFP_LLM_REPLAY_DIR: /app/tests/fixtures/llm
  AIFP_COOKIE_SECURE: "false"

services:
  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_DB: aifp
      POSTGRES_USER: aifp_owner
      POSTGRES_PASSWORD: aifp_owner_dev
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./postgres/init:/docker-entrypoint-initdb.d:ro    # creates aifp_app / aifp_readonly roles + extensions
    ports: ["127.0.0.1:5432:5432"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U aifp_owner -d aifp"]
      interval: 5s
      timeout: 3s
      retries: 20
    networks: [control]

  minio:
    image: minio/minio:latest   # dev only; staging/prod pin a digest
    command: server /data --console-address ":9001"
    environment:
      MINIO_ROOT_USER: aifp
      MINIO_ROOT_PASSWORD: aifp-dev-secret
    volumes: [minio-data:/data]
    ports: ["127.0.0.1:9000:9000", "127.0.0.1:9001:9001"]
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://localhost:9000/minio/health/live"]
      interval: 10s
      retries: 10
    networks: [control]

  migrate:
    build: { context: ../backend, target: runtime }
    command: ["alembic", "upgrade", "head"]
    environment: *backend-env
    depends_on:
      postgres: { condition: service_healthy }
    restart: "no"
    networks: [control]

  api:
    build: { context: ../backend, target: dev }
    command: ["uvicorn", "aifp.main_api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--reload"]
    environment:
      <<: *backend-env
    env_file: [./secrets.dev.env]            # AIFP_SESSION_SECRET, AIFP_PREVIEW_SIGNING_KEY
    secrets: [master_public_key]             # AIFP_MASTER_PUBLIC_KEY_FILE=/run/secrets/master_public_key
    volumes: ["../backend:/app"]
    ports: ["127.0.0.1:8000:8000"]
    depends_on:
      migrate: { condition: service_completed_successfully }
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://localhost:8000/readyz"]
      interval: 10s
      retries: 12
    networks: [control, edge]

  worker:
    build: { context: ../backend, target: dev }
    command: ["python", "-m", "aifp.main_worker"]
    environment:
      <<: *backend-env
      AIFP_WORKER_CONCURRENCY: "4"
    env_file: [./secrets.dev.env]            # + AIFP_SANDBOX_RUNNER_HMAC_SECRET
    secrets: [master_key, master_public_key] # AIFP_MASTER_KEY_FILE (+ public key for the pair check)
    ulimits: { core: 0 }                     # 09 SC-16
    volumes:
      - "../backend:/app"
      - aifp-workspaces:/srv/aifp/workspaces
    depends_on:
      migrate: { condition: service_completed_successfully }
      sandbox-runner: { condition: service_healthy }
    stop_grace_period: 90s
    networks: [control]

  sandbox-runner:
    build: { context: ../sandbox-runner }
    environment:
      AIFP_ENV: local
      AIFP_DOCKER_HOST: unix:///var/run/docker.sock
      AIFP_WORKSPACE_VOLUME: aifp-workspaces
      AIFP_SANDBOX_RUNTIME: runc
      AIFP_SANDBOX_NETWORK_PREFIX: aifp-sbx-
      AIFP_SANDBOX_MEMORY_MB: "2048"         # reduced for laptops; prod default 4096
      AIFP_SANDBOX_CPUS: "2"
      AIFP_SANDBOX_MAX_PER_HOST: "4"
      AIFP_SANDBOX_QUOTA_MODE: soft
      AIFP_EGRESS_PROXY_CONTAINER: aifp-egress-proxy-1
      AIFP_PREVIEW_GATEWAY_CONTAINER: aifp-preview-gateway-1
    env_file: [./secrets.dev.env]            # AIFP_SANDBOX_RUNNER_HMAC_SECRET
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - aifp-workspaces:/srv/aifp/workspaces
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://localhost:8100/healthz"]
      interval: 10s
      retries: 12
    networks: [control, sandbox_internal]

  preview-gateway:
    build: { context: ../preview-gateway }
    environment:
      AIFP_ENV: local
      AIFP_PREVIEW_GATEWAY_PORT: "8200"
      AIFP_PREVIEW_DOMAIN: preview.localhost:8200
      AIFP_APP_BASE_URL: http://localhost:5173
      AIFP_SANDBOX_RUNNER_ROUTES_URL: http://sandbox-runner:8100/internal/routes
    env_file: [./secrets.dev.env]            # AIFP_PREVIEW_VERIFY_KEYS, AIFP_SANDBOX_RUNNER_HMAC_SECRET
    ports: ["127.0.0.1:8200:8200"]
    networks: [edge, sandbox_internal]

  egress-proxy:
    build: { context: ./egress-proxy }
    volumes: ["./egress-proxy/squid.conf:/etc/squid/squid.conf:ro"]
    networks: [sandbox_internal, egress]

  web:
    image: node:22-bookworm-slim
    working_dir: /app
    command: ["sh", "-c", "npm ci && npm run dev -- --host 0.0.0.0 --port 5173"]
    environment:
      VITE_API_PROXY_TARGET: http://api:8000
    volumes: ["../frontend:/app"]
    ports: ["127.0.0.1:5173:5173"]
    networks: [edge, control]

networks:
  edge: {}
  control: {}
  sandbox_internal: { internal: true }
  egress: {}

volumes:
  pgdata: {}
  minio-data: {}
  aifp-workspaces: {}
```

Notes:
- This is the target shape. The committed `platform/deploy/docker-compose.dev.yml` adds each service with its first consumer: `worker` with the job queue (P1, E1.6), `secrets.dev.env` with sessions and credential sealing (P1), `egress-proxy` and the Docker socket mount on `sandbox-runner` with the Sandbox MVP (P3). Images use Python-based healthchecks because the slim base images ship without `curl`.
- In dev, Vite proxies `/api`, `/healthz` and `/readyz` to `api`, so the browser sees a single origin (SC-05). In prod, the `web` nginx container does the same.
- Sandboxes mount `aifp-workspaces` with `volume-subpath` (09 SC-28). This needs **Docker Engine ≥ 26**. Verify it in P0 (`docker run --rm --mount type=volume,src=aifp-workspaces,dst=/w,volume-subpath=test alpine true`). Named volumes avoid host-path translation problems: on Docker Desktop, a bind path seen by `sandbox-runner` inside a container is not the same path the daemon sees.
- Project git worktrees must use relative gitdir links (`git worktree add --relative-paths`, Git ≥ 2.48) so they resolve when mounted at `/workspace` inside sandboxes. Pin Git ≥ 2.48 in the backend and sandbox images.
- `docker-compose.prod.yml` uses the same service names. It removes bind mounts and `--reload`, sets `restart: unless-stopped`, adds `caddy`, and splits by host using compose profiles: `--profile control` and `--profile sandbox`.

### 5.3 Production compose differences

| Concern | Control VM (`--profile control`) | Sandbox VM (`--profile sandbox`) |
|---|---|---|
| Services | `caddy`, `web`, `api` (×2: `api-a`, `api-b`), `worker` (×N via `deploy.replicas`), `migrate`, `postgres` (unless managed), `minio` (unless cloud S3) | `caddy-preview`, `preview-gateway`, `sandbox-runner`, `egress-proxy` |
| `aifp-workspaces` volume | `driver: local`, `driver_opts: {type: nfs, o: "addr=10.0.1.20,nfsvers=4.2,rw,hard,timeo=600", device: ":/srv/aifp/workspaces"}` | `driver: local`, `driver_opts: {type: none, o: bind, device: /srv/aifp/workspaces}` |
| `worker` → runner | `AIFP_SANDBOX_RUNNER_URL=https://10.0.1.20:8100` + internal CA bundle | Runner TLS cert/key from `/etc/aifp/tls/` |
| Logging driver | `local` (max-size 20m, max-file 5) + log shipper (§11) | same |

### 5.4 Sandbox host setup (staging and production)

1. **OS:** Ubuntu Server 24.04 LTS (cgroups v2 by default), unattended security upgrades, kernel live-patch where available.
2. **Storage:** a dedicated NVMe volume formatted **XFS** and mounted at `/var/lib/docker` and `/srv/aifp` with project quotas:
   ```
   /dev/nvme1n1p1  /srv/aifp        xfs  defaults,pquota,noatime  0 2
   /dev/nvme1n1p2  /var/lib/docker  xfs  defaults,pquota,noatime  0 2
   ```
3. **Docker Engine ≥ 26** (`docker-ce` from Docker's apt repo). `/etc/docker/daemon.json`:
   ```json
   {
     "storage-driver": "overlay2",
     "userns-remap": "default",
     "live-restore": true,
     "userland-proxy": false,
     "no-new-privileges": true,
     "icc": false,
     "log-driver": "local",
     "log-opts": { "max-size": "20m", "max-file": "3" },
     "default-ulimits": { "nofile": { "Name": "nofile", "Soft": 4096, "Hard": 8192 } },
     "default-address-pools": [
       { "base": "172.20.0.0/16", "size": 24 },
       { "base": "10.240.0.0/12", "size": 26 }
     ],
     "runtimes": { "runsc": { "path": "/usr/local/bin/runsc", "runtimeArgs": ["--platform=systrap"] } },
     "default-runtime": "runc"
   }
   ```
   `default-runtime` stays `runc` for infrastructure containers. `sandbox-runner` sets `runtime=runsc` per sandbox. **userns-remap + runsc compatibility is verified in the P7 hardening spike** (09 SC-28). If it fails, remove `userns-remap` and record an ADR.
4. **gVisor:** install `runsc` from the official gVisor apt repository, pinned to a release recorded in the release manifest. Then `sudo runsc install` and `systemctl restart docker`. Smoke test: `docker run --rm --runtime=runsc alpine dmesg | head -1` prints the gVisor banner.
5. **Quota helper** (`aifp-quotad`, systemd service, root, ~150 LOC): listens on `/run/aifp/quotad.sock` (mode 0660, group `aifp-runner`, mounted into `sandbox-runner`). It exposes exactly two operations: `ensure_project(org_id, project_id)` creates `/srv/aifp/workspaces/{org}/{project}/{repo,worktrees,cache}`, assigns an XFS project ID and sets `bhard=10g`, and `remove_project(...)` reverses it. Inputs are validated as UUIDs. The runner never gets host root.
6. **Host firewall** (nftables; Docker's `DOCKER-USER` chain for container traffic):
   ```
   # container → private/metadata ranges blocked (except the egress proxy's own bridge peers)
   iptables -I DOCKER-USER -s 10.240.0.0/12 -d 169.254.0.0/16 -j DROP
   iptables -I DOCKER-USER -s 10.240.0.0/12 -d 10.0.0.0/8      -j DROP
   iptables -I DOCKER-USER -s 10.240.0.0/12 -d 172.16.0.0/12   -j DROP
   iptables -I DOCKER-USER -s 10.240.0.0/12 -d 192.168.0.0/16  -j DROP
   # inbound host
   allow 443/tcp from any (preview domain) · allow 8100/tcp, 2049/tcp from 10.0.1.10 · allow 22/tcp from bastion · drop rest
   ```
   Project networks are internal (no gateway), so these rules are a second layer.
7. **sysctl:** `fs.inotify.max_user_watches=524288`, `fs.inotify.max_user_instances=1024` (dev servers watch files), `kernel.dmesg_restrict=1`, `kernel.kptr_restrict=2`.
8. **Image pre-pull:** a systemd timer (`aifp-prepull.timer`, every 6 h and after deploy) pulls all sandbox images by digest from the release manifest. The previous release's digests are kept for rollback.
9. **Reaper (belt and braces):** `sandbox-runner` runs its own reaper (08). A systemd timer `aifp-reaper.timer` (every 5 min) also removes containers and networks whose `aifp.expires_at` label is in the past, and prunes images not in the current or previous manifest.

## 6. Egress proxy

`platform/deploy/egress-proxy/squid.conf` (normative allowlist: 09 SC-32):

```squid
# --- ports ---
http_port 3128                       # package registries (install steps)
http_port 3129                       # git hosts (git-import sandboxes only)
http_port 3130                       # Figma (the runner's design companion only)
acl port_registry localport 3128
acl port_git      localport 3129
acl port_design   localport 3130

# --- destinations ---
acl SSL_ports port 443
acl CONNECT method CONNECT
acl registries dstdomain registry.npmjs.org .npmjs.org .yarnpkg.com \
                         pypi.org files.pythonhosted.org \
                         repo.packagist.org .packagist.org \
                         api.nuget.org globalcdn.nuget.org \
                         repo.maven.apache.org repo1.maven.org \
                         plugins.gradle.org services.gradle.org
include /etc/squid/conf.d/registries-optional.conf     # e.g. codeload.github.com objects.githubusercontent.com (org opt-in)
include /etc/squid/conf.d/git-hosts.conf               # acl git_hosts dstdomain github.com gitlab.com bitbucket.org <org hosts>
acl design_hosts dstdomain .figma.com                  # a public Figma prototype: viewer, assets, fonts

acl private_dst dst 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 \
                    172.16.0.0/12 192.0.0.0/24 192.168.0.0/16 198.18.0.0/15 224.0.0.0/4 240.0.0.0/4 \
                    ::1 fc00::/7 fe80::/10

# --- policy (order matters) ---
http_access deny private_dst                 # resolves names → blocks DNS rebinding to private IPs
http_access deny !CONNECT                    # HTTPS only (no plain HTTP fetches)
http_access deny CONNECT !SSL_ports
http_access allow port_registry CONNECT registries
http_access allow port_registry CONNECT registries_optional
http_access allow port_git CONNECT git_hosts
http_access allow port_design CONNECT design_hosts
http_access deny all

# --- hygiene ---
via off
forwarded_for delete
request_header_access X-Forwarded-For deny all
cache deny all
logformat aifp %ts.%03tu %>a %Ss/%03>Hs %<st %rm %ru %un %Sh/%<a
access_log stdio:/dev/stdout aifp
```

- `sandbox-runner` regenerates `conf.d/*.conf` from org settings and sends `squid -k reconfigure`. Org-specific additions apply only to that org's sandboxes via per-network source ACLs generated alongside (`acl org_<id> src <project subnets>`).
- Sandboxes receive `HTTP_PROXY`/`HTTPS_PROXY=http://<proxy-ip-on-project-net>:3128` (or `:3129` for git) **only for the install/import exec**, and are attached to the proxy only during that exec (08).
- The runner's design companion (`POST /v1/designs/view`, `sandbox_runner.design`) is the only user of `:3130`. It belongs to no sandbox: a Playwright container on the egress network alone (no workspace mount, no capabilities, read-only root, 2 GB, two at a time) whose Chromium is pointed at `http://egress-proxy:3130`, so it reaches `*.figma.com` and nothing else. It opens a person's Figma prototype that anyone with the link can view (Figma's REST API refuses every request without a token, its prototype viewer does not), turns on the viewer's screen-reader support and reads each screen as text: the frame's name, its outline and a link per hotspot. A `frame` view returns one screen with a JPEG picture (about 70 s); a `map` follows every link from the start and each flow (minutes; the worker's `design_map` job keeps it in the project's objects for `design.view`).
- Proxy logs are shipped and correlated with `network → project` mappings (09 SC-32).

## 7. TLS and DNS

**Domains.** `APP_DOMAIN` (e.g. `factory.techraq.example`) and `PREVIEW_DOMAIN`, which must be a **different registrable domain** (e.g. `techraq-preview.example`, 09 SC-34). Staging uses `staging.` prefixes on both.

| Record | Target |
|---|---|
| `A/AAAA APP_DOMAIN` | control VM public IP |
| `A/AAAA *.PREVIEW_DOMAIN` | sandbox VM public IP |
| `CAA` both domains | `0 issue "letsencrypt.org"` |

**Caddy (control VM)** — `platform/deploy/caddy/Caddyfile.control`:
```caddy
{
  email ops@techraq.example
}
{$AIFP_APP_DOMAIN} {
  encode zstd gzip
  header {
    Strict-Transport-Security "max-age=63072000; includeSubDomains"
    -Server
  }
  reverse_proxy /api/* api-a:8000 api-b:8000 {
    lb_policy least_conn
    health_uri /api/v1/health/ready
    flush_interval -1            # SSE streaming
  }
  reverse_proxy web:8080         # nginx: SPA + security headers (09 SC-20)
}
```

**Caddy (sandbox VM)** — wildcard via DNS-01. This needs a custom Caddy build with the DNS provider module (`xcaddy build --with github.com/caddy-dns/<provider>`):
```caddy
*.{$AIFP_PREVIEW_DOMAIN} {
  tls {
    dns <provider> {env.DNS_API_TOKEN}
  }
  reverse_proxy preview-gateway:8200 {
    flush_interval -1            # HMR/websocket friendly
  }
}
```
The DNS API token is scoped to the preview zone only. An nginx + certbot DNS-plugin setup is an equivalent alternative.

**Local dev:** `*.preview.localhost` resolves to loopback in Chromium-based browsers and Firefox. Safari does not resolve `*.localhost` subdomains, so use Chrome/Edge/Firefox or add hosts entries.

## 8. Configuration reference

Settings are loaded with `pydantic-settings` (backend, sandbox-runner) and a zod-validated loader (preview-gateway). Every secret key also accepts a `*_FILE` variant (path to a Docker secret). Services read only the keys marked for them. Unknown `AIFP_*` keys log a warning.

| Key | Default | Read by | Description |
|---|---|---|---|
| `AIFP_ENV` | `local` | all | `local \| ci \| staging \| production` |
| `AIFP_LOG_LEVEL` / `AIFP_LOG_FORMAT` | `INFO` / `json` | all | `console` in local |
| `AIFP_APP_BASE_URL` | — | api, gateway | Public app origin (CSRF origin check, CSP `frame-ancestors`) |
| `AIFP_CORS_ORIGINS` | empty | api | 09 SC-05 |
| `AIFP_EMBEDDED_WORKER` | `0` | api | Run the worker loop in-process (dev only, 03 §5) |
| `AIFP_DATABASE_URL` | — | api, worker | `aifp_app` role (RLS enforced) |
| `AIFP_DATABASE_MIGRATION_URL` | — | migrate | `aifp_owner` role |
| `AIFP_DATABASE_SYSTEM_URL` | — (secret) | worker | `aifp_system` role (BYPASSRLS, 05 §2): job claim, lease, reap and partition maintenance, reading sealed provider credentials to unseal them (always filtered by organization), the budget reservation reaper and the `token_usage` rollup only; small separate pool |
| `AIFP_DB_POOL_SIZE` / `AIFP_DB_MAX_OVERFLOW` | `10` / `5` | api, worker | Per process |
| `AIFP_SESSION_SECRET` | — (secret) | api | CSRF token HMAC (SC-04) |
| `AIFP_SESSION_IDLE_TIMEOUT_MIN` / `AIFP_SESSION_ABSOLUTE_TIMEOUT_H` | `480` / `168` | api | SC-03 |
| `AIFP_COOKIE_SECURE` | `true` | api | Must be `true` outside `local` |
| `AIFP_MASTER_PUBLIC_KEY` | — | api | RSA-3072 public key (PEM) used to seal credentials (SC-14) |
| `AIFP_MASTER_KEY` | — (secret) | worker | RSA-3072 private key (PEM) used to unseal (SC-14) |
| `AIFP_MASTER_KEY_ID` / `AIFP_MASTER_KEY_PREVIOUS` | `1` / empty | api, worker | KEK version and previous private key during rotation. `…_PREVIOUS` is generation `ID - 1`, worker only. The api refuses to start with any private key outside local/ci, and requires the public key there |
| `AIFP_MAIL_BACKEND` | `console` in local/ci, else `disabled` | api | `console` writes `.eml` files to `AIFP_MAIL_OUTBOX_DIR` (local/ci only; the dev stack mounts `platform/.local/mail-outbox`), `smtp` delivers, `disabled` makes reset/verify/invite answer `503` |
| `AIFP_MAIL_FROM` / `AIFP_MAIL_OUTBOX_DIR` | `AI Factory <no-reply@localhost>` / `$TMP/aifp-mail-outbox` | api | Sender address; console outbox |
| `AIFP_SMTP_HOST`, `AIFP_SMTP_PORT`, `AIFP_SMTP_USERNAME`, `AIFP_SMTP_PASSWORD` (secret), `AIFP_SMTP_SECURITY` | — / `587` / — / — / `starttls` | api | SMTP delivery. `starttls` or `tls`; `none` only in local/ci |
| `AIFP_ALLOW_PRIVATE_PROVIDER_URLS` | `false` | api, worker | Allow providers marked `is_internal_endpoint` (self-hosted Ollama/vLLM) to use `http` and private addresses (09 SC-42) |
| `AIFP_OBJECT_STORE` | `local` | api, worker | `local \| s3` (ADR-014) |
| `AIFP_OBJECT_STORE_LOCAL_ROOT` | `/srv/aifp/objects` | api, worker | When `local` |
| `AIFP_S3_ENDPOINT`, `AIFP_S3_REGION`, `AIFP_S3_BUCKET`, `AIFP_S3_ACCESS_KEY_ID`, `AIFP_S3_SECRET_ACCESS_KEY` | — | api, worker | S3-compatible store (SigV4, path-style). In `local`/`ci` the api creates a missing bucket at startup |
| `AIFP_S3_PUBLIC_ENDPOINT` | = `AIFP_S3_ENDPOINT` | api | Browser-reachable endpoint used only to sign download URLs (dev: `http://localhost:9000` while the api reaches MinIO as `http://minio:9000`) |
| `AIFP_SIGNED_URL_TTL_S` / `AIFP_EXPORT_URL_TTL_H` | `900` / `24` | api | Object downloads / exports (03 §9) |
| `AIFP_SANDBOX_BACKEND` | `none` | worker | Where gate commands run: `none` (gates report `not_run`), `runner` (with `AIFP_SANDBOX_RUNNER_URL`, the hardened sandbox-runner) or `local` (development and CI only; refused elsewhere; no isolation) |
| `AIFP_DOCUMENT_PARSER` | `process` | worker | Where PDF, DOCX and XLSX are parsed (09 SC-26): `process` (a child process of the worker, limited on Linux) or `sandbox` (the `aifp/parser` image through the sandbox-runner, no network; needs `AIFP_SANDBOX_BACKEND=runner`; P10 slice 15) |
| `AIFP_WORKSPACE_ROOT` | `/srv/aifp/workspaces` | worker, sandbox-runner | Mount point of `aifp-workspaces`. Used by `WorkspaceService` since P3 slice 2. Windows development hosts need a short path, because git worktrees hit the 260-character path limit |
| `AIFP_API_WORKSPACE_ACCESS` | `auto` | api | How the api reaches project repositories for the file endpoints (13 §2.15): `local` (it reads `AIFP_WORKSPACE_ROOT` itself), `worker` (a worker reads for it, through the `workspace_reads` table and a `workspace_read` job), `none` (the routes are not served), or `auto` (`local` in `local` and `ci`, `worker` elsewhere). `local` is refused outside `local`/`ci`: the api has no workspace volume in staging and production (§3) |
| `AIFP_PREVIEW_SIGNING_KEY` | none | api | Secret. Ed25519 seed (32 bytes, base64) that signs preview exchange tokens (09 SC-35). Without it `POST …/preview/{id}/url` is not served. `python -m aifp.preview.tokens` prints a pair; the public half goes to the gateway's `AIFP_PREVIEW_VERIFY_KEYS` |
| `AIFP_PREVIEW_TOKEN_TTL_S` | `300` | api | Lifetime of a preview exchange token, 30 to 900 seconds |
| `AIFP_SANDBOX_RUNNER_HMAC_SECRET` | none | sandbox-runner, preview-gateway, api (local and ci) | Secret. Signs the gateway's route lookups. The runner answers `GET /internal/routes/{id}` with it (key id `gateway`, which opens nothing else). The api reads it only to answer `GET /internal/preview-routes/{id}` in `local` and `ci` with the local sandbox backend, where there is no runner to ask |
| `AIFP_PREVIEW_GATEWAY_CONTAINER` | none | sandbox-runner | The preview gateway's container name. The runner attaches it to a preview sandbox's internal network when a route is registered and detaches it when the route goes. Without it the gateway must already reach sandbox containers by name |
| `AIFP_WORKSPACE_VOLUME` | `aifp-workspaces` | sandbox-runner | Volume name for sandbox `volume-subpath` mounts |
| `AIFP_WORKER_CONCURRENCY` | `8` | worker | Async job slots per process |
| `AIFP_WORKER_EXPRESS_SLOTS` | `2` | worker | Extra job slots used only by jobs a person is waiting on (`workspace_read`, the api's file reads, 13 §2.15). Agent, gate and ingestion jobs never take them. `0` makes such jobs share the ordinary slots |
| `AIFP_JOB_LEASE_S` / `AIFP_HEARTBEAT_S` | `60` / `15` | worker | Lease semantics defined in 08 |
| `AIFP_AUDIT_RETENTION_DAYS` | `365` | worker | Audit entries older than this are exported to the object store and removed (09 SC-43); never below 30 |
| `AIFP_ALLOW_PRIVATE_PLUGIN_URLS` | `false` | api, worker | Plugin tool endpoints may be on private addresses (a self-hosted platform calling its own services; FR-PLG-03) |
| `AIFP_GATE_ACCESSIBILITY_BLOCKING` | `["critical"]` | worker | axe-core impacts that fail the `accessibility` gate where it may block (a test run that asks for it); at a build's checkpoints the browser audit only warns. `[]` never blocks (08 §B2) |
| `AIFP_GOLDEN_BUILD_ENABLED` / `AIFP_GOLDEN_BUILD_HOUR` / `AIFP_GOLDEN_BUILD_ORGANIZATION` | `false` / `2` / empty | worker, `aifp.manage` | The nightly golden build (§11): on or off, the hour it starts in the worker's local time (0-23), and the organization it runs in (slug or id) |
| `AIFP_SANDBOX_RUNNER_URL` | — | api, worker | e.g. `https://10.0.1.20:8100` |
| `AIFP_SANDBOX_RUNNER_HMAC_SECRET` / `…_PREVIOUS` | — (secret) | api, worker, sandbox-runner, gateway | SC-18 |
| `AIFP_SANDBOX_RUNNER_CA_FILE` | empty | api, worker | Internal CA for runner TLS (split topology) |
| `AIFP_SANDBOX_RUNTIME` | `runsc` | sandbox-runner, api (safety check) | `runc` allowed only in `local`/`ci` |
| `AIFP_SANDBOX_RUNNER_ID` | — | sandbox-runner | This runner's name on its Docker engine: stable across restarts, unique among runners sharing the engine. A restarted runner removes the containers its earlier process left running (P10 slice 14); unset, only expired or stopped ones are reaped |
| `AIFP_SANDBOX_CPUS` / `AIFP_SANDBOX_MEMORY_MB` / `AIFP_SANDBOX_PIDS` | `2` / `4096` / `512` | sandbox-runner | 00 §3.5 |
| `AIFP_SANDBOX_DISK_GB` / `AIFP_SANDBOX_QUOTA_MODE` | `10` / `hard` | sandbox-runner | `soft` in local/ci |
| `AIFP_SANDBOX_CMD_TIMEOUT_S` / `AIFP_SANDBOX_INSTALL_TIMEOUT_S` | `900` / `1200` | worker, sandbox-runner | 00 §3.5 |
| `AIFP_SANDBOX_MAX_LIFETIME_S` / `AIFP_PREVIEW_IDLE_TIMEOUT_S` | `14400` / `1800` | sandbox-runner | 00 §3.5 |
| `AIFP_SANDBOX_MAX_PER_HOST` / `AIFP_SANDBOX_MAX_PER_ORG` | `12` / `6` | sandbox-runner / worker | §12 sizing; SC-21 |
| `AIFP_SANDBOX_NETWORK_PREFIX` | `aifp-sbx-` | sandbox-runner | Per-project networks |
| `AIFP_SANDBOX_IMAGE_REGISTRY` | `ghcr.io/<owner>` | sandbox-runner | Images pinned by digest via manifest |
| `AIFP_EGRESS_PROXY_CONTAINER` / `AIFP_PREVIEW_GATEWAY_CONTAINER` | — | sandbox-runner | Containers the runner attaches to project networks |
| `AIFP_QUOTAD_SOCKET` | `/run/aifp/quotad.sock` | sandbox-runner | §5.4 |
| `AIFP_PREVIEW_DOMAIN` / `AIFP_PREVIEW_SCHEME` | — / `https` | api, gateway | SC-34 startup check |
| `AIFP_PREVIEW_SIGNING_KEY` | — (secret) | api | Ed25519 private key (PEM) (SC-35) |
| `AIFP_PREVIEW_VERIFY_KEYS` | — | gateway | Comma-separated Ed25519 public keys (rotation overlap) |
| `AIFP_PREVIEW_TOKEN_TTL_S` | `900` | api | ≤ 15 min |
| `AIFP_PREVIEW_GATEWAY_PORT` / `AIFP_SANDBOX_RUNNER_ROUTES_URL` | `8200` / — | gateway | Route lookups via `sandbox_internal` |
| `AIFP_LLM_PROVIDER_MODE` | `live` | worker | `live \| replay \| record` (tests, see 11) |
| `AIFP_LLM_REPLAY_DIR` | — | worker | Replay fixtures |
| `AIFP_MODEL_SEED_FILE` | `platform/backend/aifp/llm/seed/models.yaml` | seed | Model registry seed (format: 06). *P2:* not read yet; `aifp.manage seed` uses the packaged files (`seed/models.yaml`, `seed/routing.yaml`) |
| `AIFP_LLM_REQUEST_TIMEOUT_S` / `AIFP_LLM_MAX_RETRIES` | `600` / `3` | worker | Provider calls (06) |
| `AIFP_BOOTSTRAP_ANTHROPIC_API_KEY` (and per-provider equivalents) | empty | worker | Imported once into `provider_credentials` for the bootstrap org at first start, then must be removed |
| `AIFP_DEFAULT_PROJECT_BUDGET_USD` / `AIFP_DEFAULT_BUDGET_POLICY` / `AIFP_BUDGET_WARN_PCT` | `25` / `pause_for_approval` / `80` | worker, api | 00 §3.5 |
| `AIFP_TASK_TOKEN_CAP` / `AIFP_RETRY_BUDGET_PCT` | `400000` / `30` | worker | 00 §3.5 |
| `AIFP_MAX_TASK_ATTEMPTS` / `AIFP_MAX_DEBUG_CYCLES` / `AIFP_MAX_TOOL_TURNS` | `3` / `3` / `40` | worker | 00 §3.5 |
| `AIFP_RUN_MAX_WALLCLOCK_S` | `28800` | worker | 00 §3.5 |
| `AIFP_UPLOAD_MAX_MB` / `AIFP_ARCHIVE_MAX_MB` / `AIFP_ARCHIVE_MAX_UNCOMPRESSED_MB` / `AIFP_ARCHIVE_MAX_ENTRIES` / `AIFP_ARCHIVE_MAX_RATIO` | `50` / `200` / `2048` / `50000` / `100` | api, worker | SC-24/25 |
| `AIFP_ORG_STORAGE_QUOTA_GB` / `AIFP_PROJECT_DOCUMENTS_QUOTA_GB` | `5` / `2` | api | SC-21; 13 §1.10 per-project document limit |
| `AIFP_RATE_LIMIT_UPLOADS_PER_HOUR` | `200` | api | Files per project per hour (13 §1.9) |
| `AIFP_GIT_ALLOWED_HOSTS` / `AIFP_GIT_MAX_REPO_MB` / `AIFP_GIT_CLONE_DEPTH` / `AIFP_GIT_CLONE_TIMEOUT_S` | `github.com,gitlab.com,bitbucket.org` / `2048` / `50` / `600` | worker | SC-29/30 |
| `AIFP_OAUTH_JIRA_CLIENT_ID` / `..._AZURE_DEVOPS_...` / `..._LINEAR_...` / `..._GITHUB_...` (each with `_CLIENT_SECRET`) | empty | api (id), worker (id, secret) | Signing in to project-management tools (17 §6, E7). The app's redirect URI is `<AIFP_APP_BASE_URL>/api/v1/integrations/oauth/callback`; a tool without one is connected with a token |
| `AIFP_GITHUB_APP_ID` / `_SLUG` / `_CLIENT_ID` / `_CLIENT_SECRET` / `_PRIVATE_KEY` | empty | api (slug, client id), worker (id, client id and secret, private key) | The GitHub App organizations install (17 §6, E14). Its Callback URL is `<AIFP_APP_BASE_URL>/api/v1/integrations/github-app/callback`, with user authorization requested during installation (GitHub then disables the Setup URL) |
| `AIFP_TRELLO_API_KEY` | empty | api | Trello's authorization page returns a token for this key to the browser (17 §6, E7) |
| `AIFP_ALLOW_PRIVATE_INTEGRATION_URLS` | `false` | api, worker | Project-management tools on private addresses, such as a self-hosted Jira Data Center or Azure DevOps Server (17 §6, E11); plain http allowed there; audited per connection |
| `AIFP_INTEGRATION_PULL_INTERVAL_MIN` | `30` | api, worker | How often a bound project's items are pulled without being asked (17 §6, E8); `0` turns it off |
| `AIFP_RESEARCH_PROVIDER` / `AIFP_RESEARCH_API_KEY` | `none` / empty | api (whether it is on), worker (the key) | Web research for transformation dossiers (18 §2 decision 8): `brave` or `tavily` with its key, or `duckduckgo`, which needs no key and is free but best effort (the public results page, not an API). Only the search text is sent, never a client's name or code. Without it, a dossier marks every market claim an assumption |
| `AIFP_OAUTH_FIGMA_CLIENT_ID` / `AIFP_OAUTH_FIGMA_CLIENT_SECRET` | empty | api (client id), worker (both) | A Figma OAuth app (figma.com/developers/apps, scopes `file_content:read` and `current_user:read`, redirect URL `<app_base_url>/api/v1/integrations/oauth/callback`; a private app serves everyone in the Figma team that created it). Settings, Integrations then offers "Sign in with Figma"; the designer and frontend agents open a project's Figma design references with that sign-in (`design.view`: frames, layers, palette, type styles and pictures). Figma's own MCP server accepts only apps Figma approved, so the Figma plugin cannot sign in. Without a sign-in, a Figma file that anyone with the link can view is opened through the runner's design companion (§6, port `3130`): its prototype's screens, text, links and pictures. A sign-in is needed only for a private file |
| `AIFP_RATE_LIMIT_LOGIN_PER_MIN` / `AIFP_RATE_LIMIT_API_PER_MIN` / `AIFP_MAX_CONCURRENT_RUNS_PER_ORG` | `10` / `600` / `3` | api, worker | SC-21 |
| `AIFP_KILL_SWITCH_RUNS` | `false` | worker | 09 §9 containment |
| `AIFP_METRICS_ENABLED` | `true` | all | `/metrics` on the internal port |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME` | empty | all | Standard OpenTelemetry variables |
| `AIFP_FEATURE_EMBEDDINGS` | `false` | worker | ADR-009 optional embeddings |
| `AIFP_FEATURE_TERMINAL` | `true` | api, worker | Interactive terminal |
| `AIFP_FEATURE_MIGRATION` | `false` until P6 | api, worker | Mode C |
| `AIFP_FEATURE_WEB_RESEARCH` | `false` | worker | `web.research` tool |
| `AIFP_FEATURE_DEPLOYMENT_JOBS` | `false` | api, worker | §17; requires `deployment` approval |

`platform/deploy/.env.example` lists every key with placeholders. CI fails if a key used in code is missing from `.env.example` (settings-schema diff check).

## 9. Secrets delivery

| Stage | Mechanism |
|---|---|
| Local dev | Generated by `just dev-secrets` (gitignored), never reused elsewhere: `platform/deploy/secrets.dev.env` (session secret) and `platform/deploy/secrets/master_key.pem` + `master_public_key.pem` (RSA-3072 KEK). Compose mounts the PEMs as file secrets: the api gets only the public key, the worker both (`AIFP_MASTER_*_FILE`) |
| Staging/prod v1 | Docker Compose **secrets** (`secrets:` → `/run/secrets/<name>`) sourced from `/etc/aifp/secrets/*` (root:root, `0600`, encrypted disk). Services read `*_FILE` variants. Plain env files are allowed only with mode `0600` and never in the repo |
| Later | KEK in a KMS (AWS KMS / GCP KMS / Vault Transit). `AIFP_MASTER_KEY` becomes a KMS key reference and unseal becomes a KMS decrypt call |

Generation commands (run on an admin workstation, transferred via the secret store):

```bash
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out master_key.pem     # worker only
openssl pkey -in master_key.pem -pubout -out master_public_key.pem                    # api
openssl genpkey -algorithm ed25519 -out preview_signing_key.pem                       # api only
openssl pkey -in preview_signing_key.pem -pubout -out preview_verify_key.pem          # gateway
openssl rand -base64 48   # AIFP_SESSION_SECRET, AIFP_SANDBOX_RUNNER_HMAC_SECRET (separate values)
```

Distribution rule (least privilege): **api**: session secret, master *public* key, preview signing key, runner HMAC, DB `aifp_app`. **worker**: master *private* key, runner HMAC, DB `aifp_app`, S3 creds. **sandbox-runner**: runner HMAC, TLS cert. **preview-gateway**: preview verify keys, runner HMAC (route lookups). **migrate**: DB `aifp_owner` only. **seed**: DB `aifp_system` only. Rotation procedures: 09 SC-17.

## 10. Data operations

### 10.1 PostgreSQL

- **Roles and RLS:** created by `platform/deploy/postgres/init/01-roles.sql`. Extensions `citext`, `pg_trgm` and `vector` are created by the first Alembic migration as `aifp_owner` (05 §7). `pgcrypto` is not needed: ids are UUIDv7 generated in the application.
- **Workstations without Docker** (01 §7): `just db-local-setup` installs PostgreSQL 16 + pgvector from conda-forge into the git-ignored `platform/.local/`, and `just test-integration-local` runs the integration suite against it on port 54329 with the same roles script. Development and tests only.
- **Migrations on deploy:** the `migrate` one-off container runs `alembic upgrade head`, then the `seed` one-off inserts any missing registry/routing rows, before api/worker are updated. Migrations follow **expand → migrate → contract** across releases (§13). CI runs upgrade-from-previous-release and a one-step downgrade on a fresh database.
- **Backups:**
  - Continuous WAL archiving with **wal-g** to the object store: `archive_mode=on`, `archive_timeout=60`, `archive_command='wal-g wal-push %p'`. Effective RPO ≤ ~1–2 min, target **≤ 15 min**.
  - Base backup nightly (`wal-g backup-push`). Retention: 7 daily + 4 weekly. WAL is retained to match the oldest base backup.
  - Logical dump nightly (`pg_dump -Fc`), kept 14 days, for portability and per-tenant restore investigations.
  - Backups are encrypted (wal-g libsodium key or bucket SSE-KMS); the bucket is separate from the application bucket, with write-only credentials for the backup role.
- **PITR restore drill:** monthly in staging (restore to a timestamp, run the TS-Q and smoke suites). Quarterly full DR exercise (§14).
- **Maintenance jobs (worker scheduled jobs, owned by 05/08):** compaction of `run_events` older than 30 days to the object store (03 §9), rollups into `token_usage`, `VACUUM (ANALYZE)` monitoring via `pg_stat_user_tables`.
- **Baseline tuning (prod v1, 32 GiB control VM with co-located PG):** `shared_buffers=8GB`, `effective_cache_size=20GB`, `work_mem=32MB`, `maintenance_work_mem=1GB`, `max_connections=200`, `wal_compression=on`, `checkpoint_timeout=15min`, `random_page_cost=1.1`.
- Managed PostgreSQL is an acceptable alternative if it supports pgvector, RLS, `LISTEN/NOTIFY` and logical dumps. PITR is then provider-managed.

### 10.2 Object storage

| Prefix (03 §9) | Lifecycle |
|---|---|
| `objects/{org}/{project}/documents/…` | Kept for the project's lifetime. Purged 30 days after project hard-delete |
| `objects/…/logs/{run_id}.jsonl.gz` | Transition to infrequent-access tier at 30 days. Delete at 180 days |
| `objects/…/exports/{export_id}.zip` | Delete at 7 days (signed URLs valid 24 h) |
| `objects/…/workspace-bundles/` | Keep the last 14 nightly bundles plus all checkpoint bundles of the last 90 days |
| `objects/…/transcripts/` (terminal) | Delete at 30 days (09 SC-43) |

Bucket settings: block public access, versioning **on** (originals are write-once by key convention; versioning protects against bugs), default server-side encryption, access logging to a separate bucket.

**Audit anchors (09 SC-43, P10 slice 9):** the worker writes one file a day under `objects/00000000-0000-0000-0000-000000000000/00000000-0000-0000-0000-000000000000/audit-anchors/`. The platform never overwrites or deletes them.
- **Lock them:** put that prefix under object retention (S3 Object Lock in compliance mode, or MinIO bucket retention), at least 30 days.
- **Separate the people:** whoever holds the database owner role should not also hold credentials that can lift the retention.

Without both, the anchors detect a rewrite only by someone who has the database but not the bucket.

### 10.3 Workspaces

The workspace git repository is the **only copy** of generated code until export, so it is backed up explicitly:
- **On every checkpoint** (task merge / `project_versions` row): `git bundle create` of new refs → `workspace-bundles/{checkpoint_id}.bundle` (event-driven job).
- **Nightly:** full `git bundle --all` per active project.
- Restore: `git clone <bundle>` into a fresh workspace, then re-run indexing (14). Effective RPO for code = last checkpoint (≤ one task of work).

## 11. Observability

**Logs.** structlog JSON to stdout with the context fields from 03 §13, redacted by the processor (09). Shipped by Vector (or Promtail) to Loki in v1 (`platform/deploy/docker-compose.observability.yml`, opt-in). Retention 14 days hot.

**Traces.** OpenTelemetry SDK (FastAPI, SQLAlchemy, httpx, asyncpg instrumentation). Spans exist for each job, task step, LLM call (no prompt content in span attributes, only token counts, model and tier) and sandbox exec. Export via OTLP to an OTel Collector → Tempo/Jaeger (optional in v1).

**Metrics** (Prometheus, `/metrics` on internal ports only; node_exporter + cAdvisor on both VMs):

| Metric | Type | Labels |
|---|---|---|
| `aifp_http_requests_total`, `aifp_http_request_duration_seconds` | counter, histogram | `route`, `method`, `status` |
| `aifp_sse_connections` | gauge | — |
| `aifp_job_queue_depth`, `aifp_job_queue_lag_seconds` (age of oldest ready job) | gauge | `job_type` |
| `aifp_jobs_completed_total` | counter | `job_type`, `outcome` |
| `aifp_runs_active`, `aifp_runs_finished_total`, `aifp_run_duration_seconds` | gauge, counter, histogram | `run_kind`, `run_status` |
| `aifp_tasks_finished_total`, `aifp_task_attempts_total` | counter | `agent_role`, `task_status` |
| `aifp_llm_requests_total`, `aifp_llm_latency_seconds` | counter, histogram | `provider`, `model`, `model_tier`, `status` |
| `aifp_llm_tokens_total` | counter | `provider`, `model`, `kind` (`input`, `output`, `cache_read`, `cache_write`) |
| `aifp_llm_cost_usd_total` | counter | `provider`, `model` |
| `aifp_provider_circuit_open` | gauge | `provider` |
| `aifp_budget_events_total` | counter | `scope`, `kind` (`warn`, `exhausted`) |
| `aifp_sandboxes_active` | gauge | `sandbox_status`, `host` |
| `aifp_sandbox_execs_total`, `aifp_sandbox_exec_duration_seconds` | counter, histogram | `adapter`, `outcome` (`ok`, `nonzero`, `timeout`, `oom`) |
| `aifp_preview_sessions_active`, `aifp_gateway_requests_total` | gauge, counter | `status` |
| `aifp_gate_results_total` | counter | `gate_type`, `gate_status` |
| `aifp_documents_ingested_total`, `aifp_injection_findings_total` | counter | `status` / `severity` |
| `aifp_exports_total` | counter | `outcome` (`ok`, `blocked`, `overridden`) |
| `aifp_egress_denied_total` | counter | `reason` |

No metric label carries org/project IDs (cardinality). Per-tenant analytics come from the database (`token_usage`, `cost_records`).

**Dashboards (Grafana, provisioned from `platform/deploy/grafana/`):** Platform overview · Runs & agents · LLM usage, cost & cache hit ratio · Sandbox hosts · Security (findings, egress denials, policy violations, export blocks) · PostgreSQL.

**Alert rules:**

| Alert | Condition | Severity |
|---|---|---|
| `QueueLagHigh` | `aifp_job_queue_lag_seconds > 120` for 5 min | page |
| `RunFailureRateHigh` | > 30% of finished runs `failed` in 1 h (min 5 runs) | ticket |
| `SandboxHostSaturated` | host CPU > 85% for 10 min, or memory > 90%, or `/srv/aifp` disk > 80% | page |
| `ProviderErrorRateHigh` | 5xx + 429 > 10% of requests for 10 min per provider, or `aifp_provider_circuit_open == 1` for 5 min | ticket |
| `BudgetAnomaly` | org hourly spend > 3× its trailing 7-day hourly p95; any `cost_records` overspend beyond a reserved budget (should be impossible) | page |
| `EgressDeniedSpike` | `rate(aifp_egress_denied_total[10m]) > 5/s` | ticket (security) |
| `BackupStale` | last WAL push > 15 min, or last base backup > 26 h | page |
| `ReaperStuck` | sandboxes past `expires_at` > 0 for 30 min | ticket |
| `CertExpirySoon` | any TLS cert < 14 days | ticket |
| `ApiDown` | ready probe failing on all api replicas for 2 min | page |

**Nightly golden build.** A small fixed project is built end to end every night, so a broken platform or starter kit is found by the platform and never first by a client (`aifp/orchestrator/golden.py`). With `AIFP_GOLDEN_BUILD_ENABLED=true` and `AIFP_GOLDEN_BUILD_ORGANIZATION` set, the worker's maintenance queues the `golden_build` job once the worker's local hour reaches `AIFP_GOLDEN_BUILD_HOUR` (or up to three hours later, for a worker that was down), once a day. The job creates the organization's project "Golden build" the first time (FastAPI, React and PostgreSQL, so it starts from the `fastapi-react` kit; visible to the organization; plan approval off for this project, the readiness loop scoring but not fixing), then starts a `build` run (trigger `system`, `options.skip_plan_approval`) of a fixed three-feature spec: sign-in, a tasks list with create and edit, and a simple board. It spends the organization's model tokens and counts against its budget.

While the run goes on the job checks it at each maintenance pass and records its end in the project's `settings.golden.runs` (the last 30 nights):

- `passed`: with the readiness score of the delivered version (`readiness_score`, the scorecard of its commit), logged as `golden_build.passed` and raised as a `golden.passed` event;
- `failed`: with the run's status, failure reason and error, logged at error level as `golden_build.failed` (alert on it) and raised as a `golden.failed` event on the project (`run_events`, with the run);
- `skipped`: the night could not start (a run of the project still going on, no budget), logged as `golden_build.skipped`.

`python -m aifp.manage golden-build [--organization SLUG_OR_ID]` starts one now, whatever the hour and whether or not the schedule is enabled (it needs `AIFP_DATABASE_URL` and `AIFP_DATABASE_SYSTEM_URL`; a running worker builds it), records how earlier golden runs ended, prints the result as JSON and exits 1 when the build could not start.

## 12. Capacity sizing

No prices are quoted. Size first, then verify current pricing with the chosen provider.

**Sandbox concurrency math (per sandbox VM).** Each sandbox is limited to 2 vCPU / 4 GiB (00 §3.5).
- Memory is not oversubscribed: `max_sandboxes ≤ floor(0.85 × RAM_GiB / 4)`.
- CPU may be oversubscribed 2× (builds are bursty, agents spend most of their time waiting on LLMs): `max_sandboxes ≤ vCPU × 2 / 2`.
- A full-stack project in integration/preview uses about 2.5 sandboxes on average (frontend dev server, backend, database). Many run-time minutes have no live sandbox at all (LLM thinking, idle-stopped previews).

| Host | vCPU / RAM / disk | Memory bound | CPU bound | `AIFP_SANDBOX_MAX_PER_HOST` | ≈ concurrent active runs |
|---|---|---|---|---|---|
| Dev laptop (Docker Desktop: 4 CPU, 8–12 GiB; sandboxes at 2 GiB) | — | 4 | 4 | 4 | 1–2 |
| Staging VM (single host) | 8 / 32 GiB / 300 GB NVMe | 6 | 8 | 6 | 2–3 |
| Prod sandbox VM | 16 / 64 GiB / 500 GB NVMe | 13 | 16 | 12 | 8–10 (matches 03 §14 "≤ ~10 concurrent runs") |

**Disk (prod sandbox VM):** 12 × up to 10 GiB project quota in use (120 GB), plus images (~6 sandbox images × 1–3 GB, two releases ≈ 30 GB), plus resident workspaces (~200 projects × ~0.5 GB ≈ 100 GB) and headroom → **500 GB NVMe**, alert at 80%.

**Control VM (prod v1):** 8 vCPU / 32 GiB / 200 GB SSD runs `api` ×2 (2 uvicorn workers each), `worker` ×3 processes × 8 async slots, PostgreSQL co-located (8 GB `shared_buffers`) and Caddy. With managed PostgreSQL, start the database at 2 vCPU / 8 GiB / 100 GB with storage autoscaling.

**Developer workstation:** 16 GiB RAM minimum (32 GiB recommended), 4+ cores, 64 GB free disk for Docker.

## 13. CI/CD for the platform

New workflows live alongside the CLI's existing `ci.yml`, `publish.yml` and `ai-review.yml`, which stay untouched (ADR-001). Platform workflows trigger only on `platform/**`, `docs/AI_FACTORY/**` and their own files.

| Workflow | Trigger | Jobs |
|---|---|---|
| `platform-ci.yml` | PR + push to the platform default branch (paths filter) | `backend-lint` (ruff check/format, mypy --strict, import-linter) · `backend-unit` · `backend-integration` (Postgres service, Alembic up/down) · `frontend` (eslint, tsc, vitest, build) · `gateway` (tsc, vitest) · `sandbox-suite` (Docker on runner; SBX-* with runc; TS-N/TS-O/TS-Q replay scenarios) · `e2e` (compose `ci` profile + Playwright) · `security` (gitleaks, semgrep, pip-audit, `npm audit --omit=dev`, osv-scanner, Trivy fs, hadolint) · `docs-check` (links in `docs/AI_FACTORY`, `.env.example` vs settings schema) |
| `platform-release.yml` | Tag `platform-v*` or push to the default branch | Build images with buildx (multi-arch optional), Trivy image scan (fail on fixable CRITICAL/HIGH), syft SBOM, push to GHCR `:<semver>` / `:sha-<short>`, write `release-manifest.json` (all image digests incl. sandbox images, `runsc` version, skills revision SHA from `playbooks/manifest.yaml`) |
| `platform-deploy.yml` | After release on the default branch → **staging** (automatic); `workflow_dispatch` with a release tag → **production** | GitHub Environments: `staging` (no reviewer), `production` (required reviewers + wait timer). Steps: pre-pull on hosts → `migrate` → rolling update → smoke tests (`/health/ready`, login, create project, replay build of a fixture, preview reachability, SBX quick set) → auto-rollback on smoke failure |
| `platform-nightly.yml` | Schedule (nightly) | Real-model eval suite against staging with a hard budget cap (11), ZAP baseline (09 §8.6), `runsc` sandbox suite, restore drill on the first day of the month |

Skeleton (`.github/workflows/platform-ci.yml`):

```yaml
name: Platform CI
on:
  pull_request:
    paths: ["platform/**", "docs/AI_FACTORY/**", ".github/workflows/platform-*.yml"]
  push:
    branches: ["<platform-default-branch>"]
    paths: ["platform/**", "docs/AI_FACTORY/**", ".github/workflows/platform-*.yml"]
permissions:
  contents: read
concurrency: { group: platform-ci-${{ github.ref }}, cancel-in-progress: true }
jobs:
  backend-integration:
    runs-on: ubuntu-24.04
    services:
      postgres:
        image: pgvector/pgvector:pg16
        env: { POSTGRES_PASSWORD: ci, POSTGRES_USER: aifp_owner, POSTGRES_DB: aifp }
        ports: ["5432:5432"]
        options: >-
          --health-cmd "pg_isready -U aifp_owner" --health-interval 5s --health-retries 20
    defaults: { run: { working-directory: platform/backend } }
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv sync --frozen
      - run: uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head
        env: { AIFP_DATABASE_MIGRATION_URL: "postgresql+asyncpg://aifp_owner:ci@localhost:5432/aifp" }
      - run: uv run pytest -m "integration" --maxfail=1
        env:
          AIFP_ENV: ci
          AIFP_LLM_PROVIDER_MODE: replay
  # backend-lint, backend-unit, frontend, gateway, sandbox-suite, e2e, security … (same pattern)
```

Credentials: deploys use GitHub Environment secrets. For cloud APIs, prefer OIDC federation over long-lived keys (01 S-03). Host deploys use an SSH deploy user limited to `docker compose` in `/opt/aifp` (forced command wrapper).

**Branching (open decision, see report):** the CLI's CI runs on the upstream branch `2.x`. The platform needs its own default branch in the Techraq fork (e.g. `platform/main`) so upstream merges into `2.x` stay clean.

### 13.1 Release and versioning

- One release train for v1: all platform services share a version `platform-vMAJOR.MINOR.PATCH`. Tags use the `platform-v` prefix so they never trigger the CLI's npm `publish.yml`.
- `release-manifest.json` is the deployable unit: image digests, `runsc` version, sandbox image digests, skills/playbooks revision, Alembic head revision.
- **Database compatibility:** release N's code must run against schema N and N-1. Destructive schema changes (drop/rename) happen only in a later *contract* release, after no code reads the old shape.
- Feature flags (`AIFP_FEATURE_*`) gate risky capabilities independently of deploys.

### 13.2 Deploy procedure (compose, per host)

1. `docker compose --profile <control|sandbox> pull` (digests from the manifest).
2. Control VM: `docker compose run --rm migrate`.
3. Rolling restart: `api-b` → health → `api-a` → health (Caddy health-checks remove the draining instance). `worker` receives SIGTERM: it stops claiming jobs, finishes or releases the current step, and exits within `stop_grace_period: 90s`. Unfinished leases expire and are reclaimed (08).
4. Sandbox VM: put `sandbox-runner` into **drain** (no new sandboxes; running execs finish ≤ 20 min; previews continue because containers are independent of the runner, `live-restore: true`). Restart the runner, then restart `preview-gateway` (reconnects are transparent to the browser after a page refresh). The egress proxy is restarted only when its image changes.
5. Smoke tests. On failure, roll back.

### 13.3 Rollback

- **Application:** redeploy the previous `release-manifest.json` (images are still cached on hosts). Safe because each release's migrations are expand-only.
- **Bad migration:** prefer a forward fix. If data is damaged, PITR to the pre-deploy timestamp recorded by the deploy job (RTO budget 4 h). Runs resume from checkpoints (AS-07).
- **Sandbox images:** the previous digests stay pre-pulled. The runner can pin per-adapter image versions via the manifest.

## 14. Disaster recovery

| Data / component | RPO | RTO | Recovery |
|---|---|---|---|
| PostgreSQL | ≤ 15 min (WAL archive) | 4 h | Provision VM from `platform/deploy/cloud-init/`, `wal-g backup-fetch` + WAL replay to target time |
| Object store | Provider durability; versioning protects against deletes | n/a | Cross-region replication **Later** |
| Workspaces | Last checkpoint bundle (≤ one task) / nightly | 4 h | Re-clone from bundles, re-index; in-flight tasks restart from the last checkpoint |
| Sandbox VM | Stateless except workspaces | 2 h | Rebuild from cloud-init + §5.4, restore workspaces, pre-pull images |
| Control VM | Stateless except PG (if co-located) | 4 h | Rebuild, restore PG, deploy the current manifest |
| Secrets | Offline encrypted backup of `/etc/aifp/secrets` in the ops vault | 1 h | Restore before services start; losing `AIFP_MASTER_KEY` makes sealed credentials unrecoverable (users re-enter keys) |

DR exercise quarterly: rebuild staging from scratch using only backups and the manifest, then run the smoke and TS-Q suites. Record actual RPO/RTO.

## 15. Scaling path

| Trigger (03 §14) | Change |
|---|---|
| Sandbox CPU/memory contention | Add sandbox VMs (N × runner). The scheduler places sandboxes by free capacity; a project's sandboxes stay on the host that holds its workspace |
| NFS becomes a bottleneck | v1.5: worker git/file operations go through the sandbox-runner file API (03 §14); drop NFS |
| > ~50 concurrent runs | **Kubernetes v2**: `api`, `worker`, `web`, `preview-gateway` Deployments; managed PostgreSQL; sandboxes as Pods in namespace `aifp-sandboxes` with a `RuntimeClass` named `gvisor` (handler `runsc`); default-deny `NetworkPolicy` plus per-project label policies; `ResourceQuota`/`LimitRange` per namespace; egress via a Squid Deployment plus NetworkPolicy; workspaces on per-project PVCs or object-store-backed sync |
| Queue throughput / SSE fan-out (ADR-003 trigger) | Redis for SSE fan-out and rate-limit state. KEDA `ScaledObject` (PostgreSQL scaler on queue depth) for workers |
| Docker socket risk at scale | `sandbox-runner` becomes a Kubernetes controller creating Pods through the API with a narrowly scoped ServiceAccount. No root-equivalent socket |

## 16. Windows developer notes

1. **Move the repository out of OneDrive** (01 §7). Sync conflicts break `node_modules`, `.venv`, git worktrees and bind mounts. Recommended location: inside the WSL2 filesystem, e.g. `~/dev/ai-factory` in Ubuntu (`\\wsl$\Ubuntu\home\<user>\dev\ai-factory` from Windows).
2. **Docker Desktop** with the WSL2 backend and WSL integration enabled for the Ubuntu distro. Resources: ≥ 4 CPUs, 8–12 GiB RAM, 64 GB disk. gVisor is not available on Docker Desktop, so local sandboxes use `runc` (UI banner).
3. **Toolchain inside WSL2:** Python 3.12 + `uv`, Node.js 22 LTS (CI pins 22; the workstation's Node 24 works but may mask version issues), Git ≥ 2.48.
4. **Line endings:** `git config --global core.autocrlf false`. The repository's `.gitattributes` must enforce `eol=lf` for `*.sh`, `*.py`, `*.ts`, `Dockerfile`, `*.conf`. Shell scripts with CRLF fail inside containers.
5. **File watching:** run Vite and uvicorn `--reload` from the WSL filesystem. Watching across `/mnt/c` is slow and unreliable.
6. **Previews:** use Chrome/Edge/Firefox for `*.preview.localhost:8200` (§7).
7. **Ports:** make sure 5173, 8000, 8200, 5432, 9000/9001 are free (local PostgreSQL installs commonly take 5432; override with `AIFP_DEV_PG_PORT` in the compose `.env` if needed).

## 17. Deployment of generated applications

The DevOps agent (04) **generates** deployment assets for the user's project. In v1 the platform does not deploy to customer infrastructure.

| Output (in the generated project) | Source / template | Validated by |
|---|---|---|
| `Dockerfile` per service (multi-stage, non-root user, pinned base digests, healthcheck) | Stack adapter templates + `skills/aif-dockerize` references | `hadolint`, Trivy `config`; build steps executed via adapter commands in the sandbox (`build` gate) |
| `docker-compose.yml` (app + database + optional reverse proxy) and `docker-compose.override.yml` for local dev | `aif-dockerize` | Trivy `config`; `docker compose config` schema check in the sandbox (no daemon needed) |
| `.env.example` (names only, 09 SC-19) | Generated from settings schemas | Export scan |
| `.github/workflows/ci.yml` (lint, test, build) and optional `deploy.yml` template | `skills/aif-ci` references | `actionlint` |
| `deploy/` scripts: `deploy.sh`, `health-check.sh`, `rollback.sh`, `backup.sh`, `logs.sh`, `update.sh` | `skills/aif-dockerize/templates/*.sh` (reuse R11) | `shellcheck` |
| README "Deployment" section | Documentation agent | Docs review |

**Real image builds.** Sandboxes have no Docker socket (09). Building container images from generated Dockerfiles therefore needs a rootless BuildKit *builder sandbox* (`moby/buildkit` rootless). Its compatibility with `runsc` is an open item for **P9**. Until then, the `build` gate validates by running the equivalent adapter build commands and the static checks above, and the delivery report says "Docker image build not executed" explicitly. A build gate is never reported as passed when it did not run.

**Deployment jobs (`deployment_jobs`).**
- Feature-flagged off in v1 (`AIFP_FEATURE_DEPLOYMENT_JOBS=false`).
- When enabled (Later), every job requires a `deployment` approval (maintainer + org admin, two-person by default, 09 SC-40). It uses short-lived, user-supplied target credentials sealed per 09 SC-14, runs from a dedicated deploy sandbox with an egress allowlist limited to the target's API endpoints, and is fully audited.
- Candidate one-click targets (Later, unprioritised): user VM via SSH + compose, Fly.io, Render, Railway, AWS App Runner, Azure Container Apps, Google Cloud Run.

---
**Related:** [03 System Architecture](03_SYSTEM_ARCHITECTURE.md) · [05 Database Design](05_DATABASE_DESIGN.md) · [08 Execution Engine](08_EXECUTION_ENGINE.md) · [09 Security Architecture](09_SECURITY_ARCHITECTURE.md) · [10 Implementation Roadmap](10_IMPLEMENTATION_ROADMAP.md) · [11 Testing Strategy](11_TESTING_STRATEGY.md)

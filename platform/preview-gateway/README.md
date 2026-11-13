# preview-gateway

Node.js TypeScript reverse proxy that serves previews at `{preview_id}.{AIFP_PREVIEW_DOMAIN}` with signed, short-lived tokens (ADR-006; spec in [08](../../docs/AI_FACTORY/08_EXECUTION_ENGINE.md) D3–D4 and [09](../../docs/AI_FACTORY/09_SECURITY_ARCHITECTURE.md) SC-34…36).

**Status (P4 slice 45):** previews are served. `/__aifp/auth?t=<token>` exchanges a signed, single-use token for the host-only `aifp_pv` cookie; every other request needs that cookie and is proxied (HTTP and WebSocket upgrades) to the service the route source names. Without `AIFP_SANDBOX_RUNNER_ROUTES_URL`, `AIFP_SANDBOX_RUNNER_HMAC_SECRET` and `AIFP_PREVIEW_VERIFY_KEYS` only `/healthz` answers. Sessions and used tokens are in memory. Not built yet: activity reports, the rate limit, and the sandbox-runner's route endpoint (in local development the api answers the lookup).

Configuration is validated with zod (`src/config.ts`): `AIFP_ENV`, `AIFP_PREVIEW_GATEWAY_PORT` (8200), `AIFP_PREVIEW_DOMAIN` (required outside local/ci), `AIFP_APP_BASE_URL`, `AIFP_SANDBOX_RUNNER_ROUTES_URL`, plus the secrets `AIFP_PREVIEW_VERIFY_KEYS` and `AIFP_SANDBOX_RUNNER_HMAC_SECRET`. Each secret also accepts a `*_FILE` variant; setting both is an error.

```bash
npm ci
npm run dev        # tsx watch
npm test && npm run lint && npm run typecheck
npm run build && npm start
```

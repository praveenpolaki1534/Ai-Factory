# preview-gateway

Node.js TypeScript reverse proxy that will serve previews at `{preview_id}.{AIFP_PREVIEW_DOMAIN}` with signed, short-lived tokens (ADR-006; spec in [08](../../docs/AI_FACTORY/08_EXECUTION_ENGINE.md) D3–D4 and [09](../../docs/AI_FACTORY/09_SECURITY_ARCHITECTURE.md) SC-34…36).

**P0 status:** `GET /healthz` only. Every other request returns an honest `501` problem (`urn:aifp:error:not_implemented`). Proxying arrives in P4 (E4.7) and is completed in P7 (E7.2).

Configuration is validated with zod (`src/config.ts`): `AIFP_ENV`, `AIFP_PREVIEW_GATEWAY_PORT` (8200), `AIFP_PREVIEW_DOMAIN` (required outside local/ci), `AIFP_APP_BASE_URL`, `AIFP_SANDBOX_RUNNER_ROUTES_URL`, plus the secrets `AIFP_PREVIEW_VERIFY_KEYS` and `AIFP_SANDBOX_RUNNER_HMAC_SECRET`. Each secret also accepts a `*_FILE` variant; setting both is an error.

```bash
npm ci
npm run dev        # tsx watch
npm test && npm run lint && npm run typecheck
npm run build && npm start
```

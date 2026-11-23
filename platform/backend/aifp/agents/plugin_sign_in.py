"""Signing in to a plugin's MCP server (FR-PLG-04; P10 slice 27).

The connect wizard's "Sign in" for a server that answers ``401`` (Notion, Linear, Sentry, ...).
The protocol is :mod:`aifp.agents.mcp_oauth`; this module keeps each sign-in in
``plugin_oauth_grants``:

1. :func:`start` (api, ``org:manage_settings``): the server is asked without a token, its
   challenge leads to its authorization server, the platform registers as a client there (or
   uses the client id the organization gives, sealing its secret), and the person is sent to
   sign in with PKCE, a one-use state and the server as the token's ``resource``.
2. :func:`finish` (api, the callback): the state must be the person's own, unused and not
   expired; the code is sealed at once (the api never reads it back) and
   :func:`exchange_job` is queued.
3. :func:`exchange_job` (worker): the code becomes tokens; with them still in hand the worker
   asks the server what it offers (:func:`aifp.agents.org_plugins.evaluate_tools`), keeps that
   as the sign-in's ``discovery``, and seals the tokens.
4. :func:`status` (api): what the wizard shows; an install names the sign-in
   (:func:`aifp.agents.org_plugins.install`, ``oauth_grant_id``) and uses its discovery.
5. :func:`access_token` (worker, at each call): the access token, refreshed under a row lock
   when it is about to expire.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import mcp_client, mcp_oauth, org_plugins
from aifp.core.errors import ProblemError, field_error, not_found
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.netguard import UrlRejectedError, check_endpoint
from aifp.core.sealing import KeyRing, Sealer, UnsealError, aad
from aifp.core.settings import Settings
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission
from aifp.iam.service import require_org
from aifp.integrations.oauth import new_state, new_verifier, state_hash
from aifp.jobs.queue import Job, enqueue
from aifp.jobs.worker import JobContext

log = get_logger(__name__)

TABLE = "plugin_oauth_grants"
EXCHANGE_JOB = "plugin_oauth_exchange"


class SignInExpiredError(Exception):
    """The sign-in's tokens are gone or refused: a person must sign in again."""


def _aad(org_id: UUID, grant_id: UUID, purpose: str) -> bytes:
    return aad(organization_id=org_id, table=TABLE, record_id=grant_id, purpose=purpose)


def _sealed_columns(prefix: str, sealed: Any) -> dict[str, Any]:
    return {
        f"{prefix}ct": sealed.ciphertext if sealed else None,
        f"{prefix}nonce": sealed.nonce if sealed else None,
        f"{prefix}dek": sealed.wrapped_dek if sealed else None,
        f"{prefix}kek": sealed.kek_id if sealed else None,
        f"{prefix}fp": sealed.fingerprint if sealed else None,
    }


def _unseal(keyring: KeyRing, row: Any, prefix: str, associated: bytes) -> str | None:
    if getattr(row, f"{prefix}kek_id") is None:
        return None
    return keyring.unseal(
        ciphertext=bytes(getattr(row, f"{prefix}ciphertext")),
        nonce=bytes(getattr(row, f"{prefix}nonce")),
        wrapped_dek=bytes(getattr(row, f"{prefix}wrapped_dek")),
        kek_id=int(getattr(row, f"{prefix}kek_id")),
        associated_data=associated,
    )


# --- 1. start (api) ---------------------------------------------------------------------------


async def start(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    url: str,
    client_id: str | None,
    client_secret: str | None,
    scope: str | None,
    settings: Settings,
    sealer: Sealer | None,
    meta: RequestMeta,
    net: mcp_oauth.Network | None = None,
) -> tuple[UUID, str]:
    """A sign-in under way: its id and the URL to send the person to."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    net = net or mcp_oauth.Network()
    try:
        checked = await check_endpoint(
            url, allow_private=net.allow_private, resolver=org_plugins.resolve
        )
    except UrlRejectedError as exc:
        raise field_error("url", exc.message, exc.reason) from None
    try:
        await mcp_client.inspect(checked, token=None, timeout_s=15, allow_private=net.allow_private)
    except mcp_client.McpError as exc:
        if exc.code != "auth_required":
            raise field_error("url", exc.message, exc.code) from None
        challenge = exc.challenge
    else:
        raise field_error(
            "url", "This server answers without signing in: connect it without one", "no_sign_in"
        )
    redirect = mcp_oauth.redirect_uri(settings)
    try:
        auth = await mcp_oauth.server_auth(checked.url, challenge, net)
        if client_id and client_id.strip():
            client, secret, registered = client_id.strip(), client_secret or None, False
        else:
            client, secret = await mcp_oauth.register(auth, redirect, net)
            registered = True
    except mcp_oauth.SignInError as exc:
        where = "client_id" if exc.reason == "client_required" else "url"
        raise field_error(where, exc.message, exc.reason) from None
    if secret is not None and sealer is None:
        raise field_error("client_secret", "Credential sealing is not configured on this server")
    wanted = (scope or "").strip() or mcp_oauth.challenge_params(challenge).get("scope")
    wanted = wanted or " ".join(auth.scopes) or None
    grant_id = uuid7()
    secret_part, hashed = new_state()
    verifier = new_verifier()
    sealed = (
        sealer.seal(secret, _aad(org_id, grant_id, "client_secret"))
        if secret is not None and sealer is not None
        else None
    )
    await session.execute(
        text(
            "INSERT INTO plugin_oauth_grants (id, organization_id, user_id, server_url, resource, "
            "issuer, authorization_endpoint, token_endpoint, client_id, registered, client_auth, "
            "scope, redirect_uri, state_hash, code_verifier, status, client_secret_ciphertext, "
            "client_secret_nonce, client_secret_wrapped_dek, client_secret_kek_id, "
            "client_secret_fingerprint, expires_at) VALUES (:id, :o, :u, :url, :resource, "
            ":issuer, :authorize, :token, :client, :registered, :client_auth, :scope, :redirect, "
            ":hash, :verifier, 'started', :s_ct, :s_nonce, :s_dek, :s_kek, :s_fp, "
            "now() + make_interval(secs => :ttl))"
        ),
        {
            "id": grant_id, "o": org_id, "u": user_id, "url": checked.url,
            "resource": auth.resource, "issuer": auth.issuer,
            "authorize": auth.authorization_endpoint, "token": auth.token_endpoint,
            "client": client, "registered": registered,
            "client_auth": mcp_oauth.client_auth(auth, secret), "scope": wanted,
            "redirect": redirect, "hash": hashed, "verifier": verifier,
            "ttl": mcp_oauth.STATE_TTL.total_seconds(), **_sealed_columns("s_", sealed),
        },
    )  # fmt: skip
    await audit.record(
        session,
        action="org.plugin_sign_in_started",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type=TABLE,
        target_id=grant_id,
        details={"host": checked.host, "issuer": auth.issuer, "registered": registered},
    )
    authorize = mcp_oauth.authorize_url(
        auth, client_id=client, redirect=redirect, state=f"{org_id}.{grant_id}.{secret_part}",
        verifier=verifier, scope=wanted,
    )  # fmt: skip
    return grant_id, authorize


# --- 2. finish (api, the callback) ---------------------------------------------------------------


async def finish(
    session: AsyncSession,
    *,
    user_id: UUID,
    state: str,
    code: str | None,
    error: str | None,
    sealer: Sealer | None,
    meta: RequestMeta,
) -> tuple[UUID, UUID] | None:
    """The service sent the person back: check the state (theirs, unused, not expired), seal
    the code and queue its exchange. Returns (organization, sign-in), or None for a state that
    is not one."""
    parts = state.split(".")
    if len(parts) != 3:
        return None
    try:
        org_id, grant_id = UUID(parts[0]), UUID(parts[1])
        await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    except (ValueError, ProblemError):
        return None
    row = (
        await session.execute(
            text(
                "SELECT id FROM plugin_oauth_grants WHERE id = :id AND user_id = :u "
                "AND state_hash = :hash AND status = 'started' AND expires_at > now() FOR UPDATE"
            ),
            {"id": grant_id, "u": user_id, "hash": state_hash(parts[2])},
        )
    ).one_or_none()
    if row is None:
        return None

    async def failed(message: str) -> tuple[UUID, UUID]:
        await session.execute(
            text(
                "UPDATE plugin_oauth_grants SET status = 'failed', error = :e, updated_at = now() "
                "WHERE id = :id"
            ),
            {"id": grant_id, "e": message},
        )
        return org_id, grant_id

    if error or not code:
        return await failed("The sign-in was cancelled or refused at the service")
    if sealer is None:
        return await failed("This platform has not configured credential sealing")
    sealed = sealer.seal(code, _aad(org_id, grant_id, "code"))
    await session.execute(
        text(
            "UPDATE plugin_oauth_grants SET status = 'exchanging', code_ciphertext = :c_ct, "
            "code_nonce = :c_nonce, code_wrapped_dek = :c_dek, code_kek_id = :c_kek, "
            "code_fingerprint = :c_fp, updated_at = now() WHERE id = :id"
        ),
        {"id": grant_id, **_sealed_columns("c_", sealed)},
    )
    await enqueue(
        session,
        job_type=EXCHANGE_JOB,
        payload={"grant_id": str(grant_id)},
        organization_id=org_id,
        dedupe_key=f"plugin-oauth:{grant_id}",
        max_attempts=3,
    )
    await audit.record(
        session,
        action="org.plugin_sign_in_returned",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type=TABLE,
        target_id=grant_id,
    )
    return org_id, grant_id


# --- 3. the exchange (worker) -------------------------------------------------------------------


def _network(ctx: JobContext) -> mcp_oauth.Network:
    settings = ctx.services.get("settings")
    return mcp_oauth.Network(
        transport=ctx.services.get("plugin_oauth_transport"),
        allow_private=bool(getattr(settings, "allow_private_plugin_urls", False)),
    )


_GRANT = (
    "SELECT id, organization_id, server_url, resource, token_endpoint, client_id, client_auth, "
    "redirect_uri, code_verifier, status, token_expires_at, client_secret_ciphertext, "
    "client_secret_nonce, client_secret_wrapped_dek, client_secret_kek_id, code_ciphertext, "
    "code_nonce, code_wrapped_dek, code_kek_id, token_ciphertext, token_nonce, "
    "token_wrapped_dek, token_kek_id FROM plugin_oauth_grants "
    "WHERE id = :id AND organization_id = :o"
)


async def exchange_job(job: Job, ctx: JobContext) -> None:
    """Turn a returned code into tokens, look at the server with them, keep both."""
    org = job.organization_id
    grant_id = UUID(str(job.payload["grant_id"]))
    keyring: KeyRing | None = ctx.services.get("keyring")
    if org is None or ctx.system_sessions is None:
        return
    system = ctx.system_sessions

    async def fail(message: str) -> None:
        async with system() as s, s.begin():
            await s.execute(
                text(
                    "UPDATE plugin_oauth_grants SET status = 'failed', error = :e, "
                    "code_ciphertext = NULL, code_nonce = NULL, code_wrapped_dek = NULL, "
                    "code_kek_id = NULL, code_fingerprint = NULL, updated_at = now() "
                    "WHERE id = :id"
                ),
                {"id": grant_id, "e": message[:500]},
            )

    async with system() as s:
        grant = (await s.execute(text(_GRANT), {"id": grant_id, "o": org})).one_or_none()
    if grant is None or grant.status != "exchanging" or grant.code_kek_id is None:
        return  # gone, or done by an earlier delivery
    if keyring is None:
        await fail("This worker cannot read sealed values (no key ring)")
        return
    net = _network(ctx)
    try:
        code = _unseal(keyring, grant, "code_", _aad(org, grant_id, "code"))
        secret = _unseal(keyring, grant, "client_secret_", _aad(org, grant_id, "client_secret"))
        assert code is not None
        tokens = await mcp_oauth.exchange(
            grant.token_endpoint, client_id=grant.client_id, client_secret=secret, code=code,
            verifier=grant.code_verifier, redirect=grant.redirect_uri, resource=grant.resource,
            basic=grant.client_auth == "basic", net=net,
        )  # fmt: skip
        checked = await check_endpoint(
            grant.server_url, allow_private=net.allow_private, resolver=org_plugins.resolve
        )
        server, listed = await mcp_client.inspect(
            checked, token=tokens.access, timeout_s=15, allow_private=net.allow_private
        )
    except UnsealError:
        await fail("The sign-in could not be read; sign in again")
        return
    except UrlRejectedError as exc:
        await fail(f"The server's address is not allowed: {exc.message}")
        return
    except mcp_oauth.SignInError as exc:
        if exc.retryable and job.attempts < job.max_attempts:
            raise
        await fail(exc.message)
        return
    except mcp_client.McpError as exc:
        await fail(f"Signed in, but the server did not answer with the new token: {exc.message}")
        return
    async with system() as s, s.begin():
        roles = sorted(await org_plugins.agent_roles(s))
        discovery = {
            "host": checked.host,
            "server": server,
            "tools": org_plugins.evaluate_tools(listed),
            "roles": roles,
            "max_tools": org_plugins.MAX_MCP_TOOLS,
        }
        sealed = keyring.sealer().seal(
            json.dumps({"access": tokens.access, "refresh": tokens.refresh}),
            _aad(org, grant_id, "token"),
        )
        await s.execute(
            text(
                "UPDATE plugin_oauth_grants SET status = 'connected', error = NULL, "
                "scope = COALESCE(:scope, scope), token_ciphertext = :t_ct, token_nonce = "
                ":t_nonce, token_wrapped_dek = :t_dek, token_kek_id = :t_kek, token_fingerprint = "
                ":t_fp, token_expires_at = :expires, discovery = CAST(:discovery AS jsonb), "
                "discovered_at = now(), code_ciphertext = NULL, code_nonce = NULL, "
                "code_wrapped_dek = NULL, code_kek_id = NULL, code_fingerprint = NULL, "
                "updated_at = now() WHERE id = :id"
            ),
            {"id": grant_id, "scope": tokens.scope, "expires": tokens.expires_at,
             "discovery": json.dumps(discovery), **_sealed_columns("t_", sealed)},
        )  # fmt: skip
    log.info("plugin.sign_in_connected", grant_id=str(grant_id), tools=len(listed))


# --- 4. status (api) ------------------------------------------------------------------------------


async def status(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, grant_id: UUID
) -> dict[str, Any]:
    """What the wizard shows of a sign-in: never a secret."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    row = (
        await session.execute(
            text(
                "SELECT id, server_url, issuer, status, error, scope, registered, discovery, "
                "token_expires_at, created_at FROM plugin_oauth_grants "
                "WHERE organization_id = :o AND id = :id"
            ),
            {"o": org_id, "id": grant_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return dict(row._mapping)


# --- 5. the access token at a call (worker) ------------------------------------------------------


async def access_token(
    system_sessions: async_sessionmaker[AsyncSession],
    keyring: KeyRing,
    org_id: UUID,
    grant_id: UUID,
    net: mcp_oauth.Network | None = None,
) -> str:
    """The sign-in's access token, refreshed first when it expires within
    :data:`mcp_oauth.REFRESH_MARGIN`. The row is locked while refreshing, so two calls never
    spend the same refresh token. :class:`SignInExpiredError` when a person must sign in again."""
    net = net or mcp_oauth.Network()
    revoked = False
    async with system_sessions() as s, s.begin():
        grant = (
            await s.execute(text(_GRANT + " FOR UPDATE"), {"id": grant_id, "o": org_id})
        ).one_or_none()
        if grant is None or grant.status != "connected" or grant.token_kek_id is None:
            raise SignInExpiredError("the plugin's sign-in is gone: sign in again")
        try:
            raw = _unseal(keyring, grant, "token_", _aad(org_id, grant_id, "token"))
            secret = _unseal(
                keyring, grant, "client_secret_", _aad(org_id, grant_id, "client_secret")
            )
        except UnsealError:
            raise SignInExpiredError("the plugin's sign-in cannot be read") from None
        held = json.loads(raw or "{}")
        expires = grant.token_expires_at
        if expires is None or expires - mcp_oauth.REFRESH_MARGIN > datetime.now(UTC):
            return str(held["access"])
        if not held.get("refresh"):
            raise SignInExpiredError("the plugin's sign-in expired: sign in again")
        try:
            tokens = await mcp_oauth.refresh(
                grant.token_endpoint, client_id=grant.client_id, client_secret=secret,
                refresh_token=str(held["refresh"]), resource=grant.resource,
                basic=grant.client_auth == "basic", net=net,
            )  # fmt: skip
        except mcp_oauth.SignInError as exc:
            if not exc.revoked:
                raise SignInExpiredError(
                    f"the sign-in could not be refreshed: {exc.message}"
                ) from None
            # The grant is gone: recorded here, and the error raised once this commits.
            await s.execute(
                text(
                    "UPDATE plugin_oauth_grants SET status = 'failed', error = :e, "
                    "updated_at = now() WHERE id = :id"
                ),
                {"id": grant_id, "e": "The service no longer accepts the sign-in"},
            )
            revoked = True
        else:
            sealed = keyring.sealer().seal(
                # A service that does not rotate refresh tokens keeps the one it gave.
                json.dumps({"access": tokens.access, "refresh": tokens.refresh or held["refresh"]}),
                _aad(org_id, grant_id, "token"),
            )
            await s.execute(
                text(
                    "UPDATE plugin_oauth_grants SET token_ciphertext = :t_ct, token_nonce = "
                    ":t_nonce, token_wrapped_dek = :t_dek, token_kek_id = :t_kek, "
                    "token_fingerprint = :t_fp, token_expires_at = :expires, updated_at = now() "
                    "WHERE id = :id"
                ),
                {"id": grant_id, "expires": tokens.expires_at, **_sealed_columns("t_", sealed)},
            )
    if revoked:
        raise SignInExpiredError("the plugin's sign-in was revoked: sign in again")
    log.info("plugin.sign_in_refreshed", grant_id=str(grant_id))
    return tokens.access


HANDLERS = {EXCHANGE_JOB: exchange_job}

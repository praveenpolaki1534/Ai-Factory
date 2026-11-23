"""The pieces of an MCP server's OAuth sign-in that need no network (P10 slice 27)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from aifp.agents import mcp_oauth
from aifp.agents.mcp_oauth import ServerAuth
from aifp.integrations.oauth import challenge


def auth(**overrides: object) -> ServerAuth:
    values: dict[str, object] = {
        "resource": "https://mcp.example.com/mcp",
        "issuer": "https://auth.example.com",
        "authorization_endpoint": "https://auth.example.com/authorize",
        "token_endpoint": "https://auth.example.com/token",
        "registration_endpoint": "https://auth.example.com/register",
        "scopes": ("read",),
        "token_auth_methods": (),
    }
    values.update(overrides)
    return ServerAuth(**values)  # type: ignore[arg-type]


def test_a_challenge_names_the_resource_metadata_and_the_scope() -> None:
    found = mcp_oauth.challenge_params(
        'Bearer error="invalid_token", '
        'resource_metadata="https://mcp.example.com/.well-known/oauth-protected-resource", '
        'scope="read write"'
    )
    assert found["resource_metadata"].endswith("/oauth-protected-resource")
    assert found["scope"] == "read write"
    assert mcp_oauth.challenge_params(None) == {}


def test_well_known_documents_are_looked_for_before_the_path_then_at_the_origin() -> None:
    assert mcp_oauth._well_known("https://mcp.example.com/v1/mcp", "oauth-protected-resource") == [
        "https://mcp.example.com/.well-known/oauth-protected-resource/v1/mcp",
        "https://mcp.example.com/.well-known/oauth-protected-resource",
    ]
    assert mcp_oauth._well_known("https://auth.example.com", "oauth-authorization-server") == [
        "https://auth.example.com/.well-known/oauth-authorization-server"
    ]


def test_the_client_proves_itself_the_way_the_server_takes() -> None:
    assert mcp_oauth.client_auth(auth(), None) == "none"  # a public client (registered)
    assert mcp_oauth.client_auth(auth(), "s3cret") == "post"
    basic_only = auth(token_auth_methods=("client_secret_basic",))
    assert mcp_oauth.client_auth(basic_only, "s3cret") == "basic"
    both = auth(token_auth_methods=("client_secret_basic", "client_secret_post"))
    assert mcp_oauth.client_auth(both, "s3cret") == "post"


def test_the_sign_in_url_carries_pkce_the_state_and_the_resource() -> None:
    url = mcp_oauth.authorize_url(
        auth(),
        client_id="client-1",
        redirect="http://localhost:5182/api/v1/plugins/oauth/callback",
        state="org.grant.secret",
        verifier="v" * 64,
        scope="read",
    )
    sent = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith("https://auth.example.com/authorize?")
    assert sent == {
        "response_type": "code",
        "client_id": "client-1",
        "redirect_uri": "http://localhost:5182/api/v1/plugins/oauth/callback",
        "state": "org.grant.secret",
        "code_challenge": challenge("v" * 64),
        "code_challenge_method": "S256",
        "resource": "https://mcp.example.com/mcp",
        "scope": "read",
    }
    # An authorization endpoint with its own query keeps it.
    kept = mcp_oauth.authorize_url(
        auth(authorization_endpoint="https://auth.example.com/authorize?tenant=a"),
        client_id="c", redirect="r", state="s", verifier="v" * 64, scope=None,
    )  # fmt: skip
    assert kept.startswith("https://auth.example.com/authorize?tenant=a&")
    assert "scope=" not in kept

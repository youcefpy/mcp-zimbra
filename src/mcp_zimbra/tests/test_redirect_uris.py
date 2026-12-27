import asyncio

import pytest
from mcp.server.auth.provider import RegistrationError
from mcp.shared.auth import OAuthClientInformationFull

from mcp_zimbra.auth import ZimbraAuth


@pytest.fixture
def provider():
    return ZimbraAuth()


def register(provider, *uris):
    client = OAuthClientInformationFull(client_id="c1", redirect_uris=list(uris))
    asyncio.run(provider.register_client(client))


@pytest.mark.parametrize("uri", [
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "http://localhost:6274/oauth/callback",
    "http://127.0.0.1:5555/callback",
    "https://callback.mistral.ai/v1/integrations_auth/oauth2_callback",
])
def test_allowed_redirect_uris(provider, uri, monkeypatch):
    monkeypatch.delenv("ALLOWED_REDIRECT_URIS", raising=False)  # it is optional
    register(provider, uri)
    assert "c1" in provider.clients


@pytest.mark.parametrize("uri", [
    "https://evil.example/callback",
    "http://claude.ai/api/mcp/auth_callback",             # wrong scheme
    "https://claude.ai.evil.example/api/mcp/auth_callback",  # lookalike host
    "https://claude.ai/other",                            # wrong path
    "http://localhost.evil.example/callback",             # not a real loopback
    "http://localhost@evil.example/callback",             # userinfo trick
    "https://localhost/callback",                         # loopback only over http
])
def test_other_redirect_uris_are_rejected(provider, uri):
    with pytest.raises(RegistrationError):
        register(provider, uri)
    assert "c1" not in provider.clients


def test_one_bad_uri_rejects_the_whole_registration(provider):
    with pytest.raises(RegistrationError):
        register(provider, "https://claude.ai/api/mcp/auth_callback",
                 "https://evil.example/callback")
    assert "c1" not in provider.clients


def test_extra_uris_can_be_allowed_by_configuration(provider, monkeypatch):
    monkeypatch.setenv("ALLOWED_REDIRECT_URIS", "https://app.example/cb")
    register(provider, "https://app.example/cb")
    assert "c1" in provider.clients
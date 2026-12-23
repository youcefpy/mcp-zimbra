import asyncio

import pytest
from cryptography.fernet import Fernet
from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull

from mcp_zimbra import login as login_module
from mcp_zimbra.auth import ZimbraAuth


@pytest.fixture(autouse=True)
def encryption_key(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())



@pytest.fixture
def provider(monkeypatch):
    instance = ZimbraAuth()
    monkeypatch.setattr(login_module, "auth", instance)
    return instance


@pytest.fixture
def flow(provider):
    client = OAuthClientInformationFull(
        client_id="test-client", redirect_uris=["http://localhost/callback"]
    )
    params = AuthorizationParams(
        state="abc",
        scopes=[],
        code_challenge="challenge",
        redirect_uri="http://localhost/callback",
        redirect_uri_provided_explicitly=True,
    )
    asyncio.run(provider.register_client(client))
    url = asyncio.run(provider.authorize(client, params))
    return client, url.split("rid=")[1]
"""Ends of a session: refused password, sign out, and unused registrations."""
import asyncio
import smtplib
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastmcp import Client
from imap_tools import MailboxLoginError
from starlette.testclient import TestClient

from mcp_zimbra import auth as auth_module
from mcp_zimbra import common, server
from mcp_zimbra.config import BASE_URL
from mcp_zimbra.ratelimit import FailureLimiter
from mcp_zimbra.storage import persist
from mcp_zimbra.tests.account import ACCOUNT
from mcp_zimbra.tests.test_auth import new_login
from mcp_zimbra.tests.test_login import exchange, get_code
from mcp_zimbra.tools import search_emails
from mcp_zimbra.tools.sign_out import sign_out

REDIRECT = "http://localhost/callback"


@pytest.fixture
def session(provider, flow, monkeypatch):
    """A signed in user, with a second session that must never be touched."""
    client, rid = flow
    token = exchange(provider, client, get_code(provider, rid))
    other = new_login(provider, client, ACCOUNT)
    monkeypatch.setattr(common, "auth", provider)
    current = SimpleNamespace(token=token.access_token)
    monkeypatch.setattr(common, "get_access_token", lambda: current)
    return SimpleNamespace(provider=provider, token=token, other=other)


def assert_only_the_other_session_is_left(session):
    provider, other = session.provider, session.other
    assert set(provider.accounts) == {other.access_token, other.refresh_token}
    assert set(provider.access_tokens) == {other.access_token}
    assert set(provider.refresh_tokens) == {other.refresh_token}


def refused(text):
    return MailboxLoginError(("NO", [text]), "OK")


def search(error):
    tool = common.with_clear_login_errors(search_emails.search_emails)
    with patch.object(search_emails, "MailBox") as mailbox:
        mailbox.return_value.login.side_effect = error
        return tool()


def test_refused_password_closes_the_session(session):
    with pytest.raises(PermissionError, match="sign in again"):
        search(refused(b"[AUTHENTICATIONFAILED] LOGIN failed"))
    assert_only_the_other_session_is_left(session)


@pytest.mark.parametrize("text", [
    b"[UNAVAILABLE] Temporary authentication failure", b"Too many connections"
])
def test_temporary_refusal_keeps_the_session(session, text):
    with pytest.raises(RuntimeError, match="try again later"):
        search(refused(text))
    assert session.provider.get_credentials(session.token.access_token) == ACCOUNT


def test_other_errors_are_unchanged(session):
    with pytest.raises(TimeoutError):
        search(TimeoutError("slow"))
    assert session.token.access_token in session.provider.accounts


def test_async_tools_and_smtp_refusals(session):
    async def send():
        raise smtplib.SMTPAuthenticationError(535, b"refused")

    with pytest.raises(PermissionError, match="nothing was sent"):
        asyncio.run(common.with_clear_login_errors(send)())
    assert session.token.access_token in session.provider.accounts


def test_temporary_smtp_refusal_does_not_blame_the_password(session):
    async def send():
        raise smtplib.SMTPAuthenticationError(454, b"Temporary failure")

    with pytest.raises(RuntimeError, match="nothing was sent; try again later"):
        asyncio.run(common.with_clear_login_errors(send)())
    assert session.token.access_token in session.provider.accounts


def test_sign_out_deletes_the_password(session):
    assert sign_out() == {"status": "signed_out"}
    assert_only_the_other_session_is_left(session)


def test_registered_tools_keep_their_description_and_parameters():
    async def tools():
        async with Client(server.mcp) as client:
            return {tool.name: tool for tool in await client.list_tools()}

    tools = asyncio.run(tools())
    assert "sign_out" in tools and len(tools) == 12
    assert set(tools["send_email"].input_schema["properties"]) == {"to", "subject", "body"}
    assert "ONE recipient" in tools["send_email"].description


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(auth_module, "registration_limiter", FailureLimiter(3, 3600))
    provider = server.mcp.auth
    for name in ("clients", "unused_clients"):
        monkeypatch.setattr(provider, name, {})
    app = server.mcp.http_app(host_origin_protection=False)
    with TestClient(app, base_url=BASE_URL) as client:
        yield client


def register(web):
    return web.post("/register", json={"redirect_uris": [REDIRECT]})


def test_assistants_can_revoke_their_token(web, monkeypatch):
    provider = server.mcp.auth
    monkeypatch.setattr(provider, "accounts", {})
    answer = register(web).json()
    client = provider.clients[answer["client_id"]]
    token = new_login(provider, client, ACCOUNT)
    assert "revocation_endpoint" in web.get(
        "/.well-known/oauth-authorization-server"
    ).json()
    response = web.post("/revoke", data={
        "token": token.refresh_token,
        "client_id": answer["client_id"],
        "client_secret": answer["client_secret"],
    })
    assert response.status_code == 200
    assert provider.accounts == {}


def test_registrations_are_limited_by_address(web):
    assert [register(web).status_code for _ in range(5)] == [201, 201, 201, 400, 400]
    assert "Too many" in register(web).json()["error_description"]
    assert len(server.mcp.auth.clients) == 3


@pytest.mark.parametrize("saved", [False, True])
def test_only_unused_clients_are_forgotten(provider, flow, tmp_path, saved):
    database = persist(provider, str(tmp_path / "mcp.db")) if saved else None
    client, _ = flow
    used = client.model_copy(update={"client_id": "used"})
    unused = client.model_copy(update={"client_id": "unused"})
    recent = client.model_copy(update={"client_id": "recent"})
    asyncio.run(provider.register_client(used))
    asyncio.run(provider.register_client(unused))
    new_login(provider, used, ACCOUNT)
    assert "used" not in provider.unused_clients
    provider.unused_clients["unused"] = 0  # registered long ago
    asyncio.run(provider.register_client(recent))
    assert "used" in provider.clients and "recent" in provider.clients
    assert "unused" not in provider.clients
    assert "unused" not in provider.unused_clients
    if database:
        database.close()

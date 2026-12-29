import asyncio
import os
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from imap_tools import MailboxLoginError
from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp_zimbra import auth as auth_module
from mcp_zimbra import login as login_module
from mcp_zimbra.auth import ZimbraAuth
from mcp_zimbra.common import EMAIL_PATTERN
from mcp_zimbra.config import IMAP_HOST
from mcp_zimbra.connection import MailBox
from mcp_zimbra.crypto import decrypt
from mcp_zimbra.ratelimit import FailureLimiter
from mcp_zimbra.tests.account import ACCOUNT

# Optional: a real mailbox, only for the two tests that need one
IMAP_USER = os.getenv("IMAP_USER")
IMAP_PASSWORD = os.getenv("IMAP_PASSWORD")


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

def get_code(provider, rid):
    url = asyncio.run(provider.complete_authorization(rid, ACCOUNT))
    return url.split("code=")[1].split("&")[0]


def exchange(provider, client, value):
    code = asyncio.run(provider.load_authorization_code(client, value))
    return asyncio.run(provider.exchange_authorization_code(client, code))


def test_the_length_of_an_email_address_is_limited():
    domain = "@example.com"
    longest = "a" * (254 - len(domain)) + domain
    assert EMAIL_PATTERN.fullmatch(longest)
    assert not EMAIL_PATTERN.fullmatch("a" + longest)


def test_a_huge_email_address_does_not_freeze_the_server():
    """Without the limit, the time grows with the square of the length."""
    start = time.monotonic()
    assert not EMAIL_PATTERN.fullmatch("x@" + "." * 10_000 + "@")
    assert time.monotonic() - start < 1


def test_init(provider):
    assert provider.pending == {}
    assert provider.accounts == {}


def test_authorize(provider, flow):
    _, rid = flow
    assert rid in provider.pending


def test_complete_authorization(provider, flow):
    _, rid = flow
    value = get_code(provider, rid)
    email, encrypted = provider.code_accounts[value]
    assert (email, decrypt(encrypted)) == ACCOUNT
    assert "secret" not in str(provider.code_accounts)
    assert provider.accounts == {}  # a code is not a token, and is never saved
    assert rid not in provider.pending


def test_exchange_authorization_code(provider, flow):
    client, rid = flow
    value = get_code(provider, rid)
    token = exchange(provider, client, value)
    assert provider.get_credentials(token.access_token) == ACCOUNT
    assert value not in provider.code_accounts
    assert provider.get_credentials(token.refresh_token) == ACCOUNT


def test_exchange_refresh_token(provider, flow):
    client, rid = flow
    token = exchange(provider, client, get_code(provider, rid))
    refresh = asyncio.run(provider.load_refresh_token(client, token.refresh_token))
    new = asyncio.run(provider.exchange_refresh_token(client, refresh, []))
    assert provider.get_credentials(new.access_token) == ACCOUNT
    assert new.access_token != token.access_token
    assert token.refresh_token not in provider.accounts   # the old refresh token is gone


def test_link_tokens(provider):
    token = SimpleNamespace(access_token="a", refresh_token="r")
    provider._link_tokens(ACCOUNT, token)
    assert provider.accounts == {"a": ACCOUNT, "r": ACCOUNT}


def test_verify_credentials_success():
    with patch.object(auth_module, "MailBox"):
        assert auth_module.verify_credentials(*ACCOUNT) is True


def test_verify_credentials_failure():
    error = MailboxLoginError(("NO", []), "OK")
    with patch.object(auth_module, "MailBox") as mailbox:
        mailbox.return_value.login.side_effect = error
        assert auth_module.verify_credentials(*ACCOUNT) is False

@pytest.mark.parametrize("valid, status", [(True, 302), (False, 200)])
def test_login_page(provider, flow, valid, status):
    _, rid = flow
    app = Starlette(routes=[
        Route("/login", login_module.login_page, methods=["GET", "POST"])
    ])
    web = TestClient(app)
    assert 'type="password"' in web.get(f"/login?rid={rid}").text

    data = {"rid": rid, "email": ACCOUNT[0], "password": ACCOUNT[1]}
    with patch.object(login_module, "verify_credentials", return_value=valid):
        response = web.post("/login", data=data, follow_redirects=False)
    assert response.status_code == status
    assert login_module.auth is provider

@pytest.mark.skipif(
    not(IMAP_USER and IMAP_PASSWORD),
    reason="IMAP_USER and IMAP_PASSWORD are not set"
)
class TestLogin:
    def test_connection_imap(self):
        with MailBox(host=IMAP_HOST,timeout=10).login(str(IMAP_USER),str(IMAP_PASSWORD)) as mailbox:
            assert mailbox.folder.exists("INBOX")

    def test_connection_with_wrong_password(self):
        with pytest.raises(MailboxLoginError):
            MailBox(IMAP_HOST).login(str(IMAP_USER), "wrong-password")

@pytest.fixture(autouse=True)
def fresh_limiters(monkeypatch):
    monkeypatch.setattr(login_module, "email_limiter", FailureLimiter(5, 900))
    monkeypatch.setattr(login_module, "ip_limiter", FailureLimiter(20, 900))


def post_login(provider, flow, valid):
    _, rid = flow
    app = Starlette(routes=[Route("/login", login_module.login_page, methods=["GET", "POST"])])
    web = TestClient(app)
    data = {"rid": rid, "email": ACCOUNT[0], "password": "x"}
    with patch.object(login_module, "verify_credentials", return_value=valid) as check:
        responses = [web.post("/login", data=data, follow_redirects=False) for _ in range(6)]
    return responses, check


def test_too_many_failures_block_the_login(provider, flow):
    responses, check = post_login(provider, flow, valid=False)
    assert [r.status_code for r in responses[:5]] == [200] * 5
    assert responses[5].status_code == 429
    assert check.call_count == 5  # the 6th attempt never reaches OVH
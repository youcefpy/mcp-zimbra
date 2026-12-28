"""Error cases of the login page: expired request, mail server unreachable."""
import asyncio
import time
from imaplib import IMAP4
from unittest.mock import patch

import httpx
import pytest
from imap_tools import MailboxLoginError
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp_zimbra import auth as auth_module
from mcp_zimbra import login as login_module
from mcp_zimbra.ratelimit import FailureLimiter

EMAIL, PASSWORD = "user@example.com", "my-mailbox-password"


@pytest.fixture(autouse=True)
def fresh_limiters(monkeypatch):
    monkeypatch.setattr(login_module, "email_limiter", FailureLimiter(5, 900))
    monkeypatch.setattr(login_module, "ip_limiter", FailureLimiter(20, 900))


@pytest.fixture
def web():
    route = Route("/login", login_module.login_page, methods=["GET", "POST"])
    return TestClient(Starlette(routes=[route]))


def sign_in(web, rid):
    data = {"rid": rid, "email": EMAIL, "password": PASSWORD}
    return web.post("/login", data=data, follow_redirects=False)


@pytest.mark.parametrize("url", ["/login", "/login?rid=unknown"])
def test_unknown_request_is_refused(provider, web, url):
    response = web.get(url)
    assert response.status_code == 400
    assert "expired" in response.text


def test_expired_request_never_checks_the_password(provider, flow, web):
    _, rid = flow
    client, params, *_ = provider.pending[rid]
    provider.pending[rid] = (client, params, 0)  # expired long ago

    with patch.object(login_module, "verify_credentials") as check:
        response = sign_in(web, rid)
    assert response.status_code == 400
    check.assert_not_called()


@pytest.mark.parametrize(
    "error", [TimeoutError("slow"), ConnectionRefusedError(), IMAP4.error("bye")]
)
def test_unreachable_mail_server(provider, flow, web, error):
    _, rid = flow
    with patch.object(login_module, "verify_credentials", side_effect=error):
        # More attempts than the limit: a server failure must not block the user
        responses = [sign_in(web, rid) for _ in range(6)]
    assert [response.status_code for response in responses] == [503] * 6
    assert PASSWORD not in responses[0].text

    # The same request still works once the server is back
    with patch.object(login_module, "verify_credentials", return_value=True):
        assert sign_in(web, rid).status_code == 302


def test_attempts_sent_at_the_same_time_are_limited(provider, flow):
    _, rid = flow
    calls = []

    def slow_refusal(email, password):
        calls.append(password)
        time.sleep(0.1)
        return False

    async def attack():
        route = Route("/login", login_module.login_page, methods=["GET", "POST"])
        transport = httpx.ASGITransport(Starlette(routes=[route]))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
            data = {"rid": rid, "email": EMAIL, "password": PASSWORD}
            return await asyncio.gather(*[web.post("/login", data=data) for _ in range(20)])

    with patch.object(login_module, "verify_credentials", slow_refusal):
        responses = asyncio.run(attack())
    assert len(calls) == 5
    assert [r.status_code for r in responses].count(429) == 15


def test_a_successful_login_is_not_counted(provider, flow, web):
    _, rid = flow
    with patch.object(login_module, "verify_credentials", return_value=True):
        assert sign_in(web, rid).status_code == 302
    assert login_module.email_limiter.failures == {}
    assert login_module.ip_limiter.failures == {}


@pytest.mark.parametrize("field", ["email", "password"])
def test_control_characters_never_reach_the_mail_server(provider, flow, web, field):
    _, rid = flow
    data = {"rid": rid, "email": EMAIL, "password": PASSWORD}
    data[field] += "\r\nA1 NOOP"
    with patch.object(login_module, "verify_credentials") as check:
        response = web.post("/login", data=data)
    assert "Invalid email or password" in response.text
    check.assert_not_called()


@pytest.mark.parametrize("field", ["email", "password"])
def test_accents_are_refused_with_a_clear_error(provider, flow, web, field):
    _, rid = flow
    data = {"rid": rid, "email": EMAIL, "password": PASSWORD}
    data[field] = "\u00e9" + data[field]
    with patch.object(login_module, "verify_credentials") as check:
        response = web.post("/login", data=data)
    assert "not supported" in response.text
    check.assert_not_called()
    assert login_module.email_limiter.failures == {}  # not a wrong password


def test_pages_cannot_be_framed_or_cached(provider, flow, web):
    _, rid = flow
    with patch.object(login_module, "verify_credentials", return_value=False):
        pages = [web.get("/login"), web.get(f"/login?rid={rid}"), sign_in(web, rid)]
    for page in pages:
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert page.headers["cache-control"] == "no-store"
    with patch.object(login_module, "verify_credentials", return_value=True):
        assert sign_in(web, rid).headers["cache-control"] == "no-store"


def test_a_short_name_is_not_an_email_address(provider, flow, web):
    _, rid = flow
    with patch.object(login_module, "verify_credentials") as check:
        response = web.post("/login", data={"rid": rid, "email": "bob", "password": "x"})
    assert "full email address" in response.text
    check.assert_not_called()


def test_temporary_refusal_is_not_a_wrong_password(provider, flow, web):
    _, rid = flow
    refusal = MailboxLoginError(("NO", [b"[UNAVAILABLE] Try later"]), "OK")
    with patch.object(auth_module, "MailBox") as mailbox:
        mailbox.return_value.login.side_effect = refusal
        responses = [sign_in(web, rid) for _ in range(6)]
    assert [response.status_code for response in responses] == [503] * 6

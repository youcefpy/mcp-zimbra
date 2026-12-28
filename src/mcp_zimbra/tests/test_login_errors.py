"""Error cases of the login page: expired request, mail server unreachable."""
import asyncio
import time
from imaplib import IMAP4
from unittest.mock import patch

import httpx
import pytest
from imap_tools import MailboxFolderSelectError, MailboxLoginError, MailboxLogoutError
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
    monkeypatch.setattr(login_module, "attempts", {})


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


@pytest.mark.parametrize("step", ["open the inbox", "log out"])
def test_mail_server_error_after_the_password(provider, flow, web, step):
    """The password was accepted: this is not a failed login, nor an error 500."""
    _, rid = flow
    data = ("NO", [b"[SERVERBUG] Internal error"])
    with patch.object(auth_module, "MailBox") as mailbox:
        login = mailbox.return_value.login
        if step == "open the inbox":
            login.side_effect = MailboxFolderSelectError(data, "OK")
        else:
            login.return_value.__exit__.side_effect = MailboxLogoutError(data, "BYE")
        response = sign_in(web, rid)
    assert response.status_code == 503
    assert "Mail server unreachable" in response.text
    assert login_module.email_limiter.failures == {}
    assert login_module.ip_limiter.failures == {}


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
            # Different passwords: the same form sent again is only checked once
            forms = [{"rid": rid, "email": EMAIL, "password": str(n)} for n in range(20)]
            return await asyncio.gather(*[web.post("/login", data=f) for f in forms])

    with patch.object(login_module, "verify_credentials", slow_refusal):
        responses = asyncio.run(attack())
    assert len(calls) == 5
    assert [r.status_code for r in responses].count(429) == 15


def send_together(forms, delay=0.0):
    """Send forms to the login page, each one delay seconds after the previous."""

    async def send():
        route = Route("/login", login_module.login_page, methods=["GET", "POST"])
        transport = httpx.ASGITransport(Starlette(routes=[route]))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:

            async def post(position, form):
                await asyncio.sleep(position * delay)
                return await web.post("/login", data=form)

            return await asyncio.gather(*[post(n, f) for n, f in enumerate(forms)])

    return asyncio.run(send())


# The second click comes during the check, then just after the end of the login
@pytest.mark.parametrize(("check_seconds", "delay"), [(0.3, 0.05), (0, 0.3)])
def test_a_double_click_signs_in_once(provider, flow, check_seconds, delay):
    _, rid = flow
    calls = []

    def accept(email, password):
        calls.append(email)
        time.sleep(check_seconds)
        return True

    form = {"rid": rid, "email": EMAIL, "password": PASSWORD}
    with patch.object(login_module, "verify_credentials", accept):
        first, second = send_together([form, form], delay)
    assert first.status_code == second.status_code == 302
    assert first.headers["location"] == second.headers["location"]
    assert len(calls) == 1
    assert len(provider.code_accounts) == 1


def test_a_finished_login_is_not_given_with_another_password(provider, flow):
    _, rid = flow
    form = {"rid": rid, "email": EMAIL, "password": PASSWORD}
    with patch.object(login_module, "verify_credentials", return_value=True):
        first, second = send_together([form, form | {"password": "other"}], 0.3)
    assert first.status_code == 302
    assert second.status_code == 400
    assert "location" not in second.headers


def test_a_request_that_expires_during_the_check(provider, flow, web):
    _, rid = flow

    def accept_too_late(email, password):
        client, params, _ = provider.pending[rid]
        provider.pending[rid] = (client, params, 0)
        return True

    with patch.object(login_module, "verify_credentials", accept_too_late):
        response = sign_in(web, rid)
    assert response.status_code == 400
    assert "expired" in response.text


def test_a_refused_password_can_be_sent_again(provider, flow, web):
    _, rid = flow
    with patch.object(login_module, "verify_credentials", return_value=False) as check:
        assert "Invalid" in sign_in(web, rid).text
        assert "Invalid" in sign_in(web, rid).text
    assert check.call_count == 2
    assert login_module.attempts == {}  # no password is kept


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

"""Error cases of the login page: expired request, mail server unreachable."""
from imaplib import IMAP4
from unittest.mock import patch

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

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

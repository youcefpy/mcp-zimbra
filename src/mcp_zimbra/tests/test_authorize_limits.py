"""Anyone can start a login: these requests must not fill the memory."""
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from mcp_zimbra import auth as auth_module
from mcp_zimbra import server
from mcp_zimbra.login import auth
from mcp_zimbra.ratelimit import FailureLimiter

CALLBACK = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture
def web(monkeypatch):
    """The real application, with empty and small limits."""
    monkeypatch.setattr(auth, "pending", {})
    monkeypatch.setattr(auth, "clients", {})
    monkeypatch.setattr(auth, "unused_clients", {})
    monkeypatch.setattr(auth_module, "registration_limiter", FailureLimiter(20, 3600))
    monkeypatch.setattr(auth_module, "authorize_limiter", FailureLimiter(3, 300))
    return browser("203.0.113.1")


def browser(address):
    return TestClient(
        server.mcp.http_app(),
        base_url="http://localhost:8000",
        client=(address, 1234),
        follow_redirects=False,
    )


def register(web, **metadata):
    data = {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
    return web.post("/register", json=data | metadata)


def start_login(web, client_id, **changes):
    """Return where the browser is sent, and the error if there is one."""
    data = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": CALLBACK,
        "code_challenge": "x" * 43,
        "code_challenge_method": "S256",
        "state": "s" * 500,
    }
    response = web.post("/authorize", data=data | changes)
    assert response.status_code == 302
    url = urlparse(response.headers["location"])
    return url.path, parse_qs(url.query).get("error", [None])[0]


@pytest.mark.parametrize("field", ["state", "code_challenge", "resource"])
def test_a_large_request_is_refused(web, field):
    client_id = register(web).json()["client_id"]
    value = "https://example.com/" + "x" * 20_000
    assert start_login(web, client_id, **{field: value})[1] == "invalid_request"
    assert auth.pending == {}


def test_large_client_metadata_is_refused(web):
    response = register(web, client_name="x" * 20_000)
    assert response.status_code == 400
    assert auth.clients == {}


def test_requests_are_limited_for_each_address(web):
    client_id = register(web).json()["client_id"]
    for _ in range(3):
        assert start_login(web, client_id) == ("/login", None)
    assert start_login(web, client_id)[1] == "temporarily_unavailable"
    assert len(auth.pending) == 3
    # The other users are not blocked
    assert start_login(browser("203.0.113.2"), client_id) == ("/login", None)


def test_the_total_is_limited_until_the_requests_expire(web, monkeypatch):
    monkeypatch.setattr(auth_module, "MAX_PENDING", 2)
    client_id = register(web).json()["client_id"]
    assert start_login(web, client_id) == ("/login", None)
    assert start_login(web, client_id) == ("/login", None)
    assert start_login(web, client_id)[1] == "temporarily_unavailable"

    for rid, (client, params, _) in list(auth.pending.items()):
        auth.pending[rid] = (client, params, 0)
    assert start_login(web, client_id) == ("/login", None)
    assert len(auth.pending) == 1

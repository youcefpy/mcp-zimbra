"""The login form is accepted from BASE_URL, even when a proxy hides the HTTPS."""
from unittest.mock import patch

import fastmcp
import pytest
from starlette.testclient import TestClient

from mcp_zimbra import config, server, storage

PUBLIC_HOST = "mail.example.com"
BASE_URL = f"https://{PUBLIC_HOST}"


@pytest.fixture
def start(monkeypatch):
    """Build the real application with the options that main() gives to run()."""
    monkeypatch.setattr(config, "IMAP_HOST", "imap.example.com")
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(server, "SERVER_HOST", "0.0.0.0")  # as in Docker
    monkeypatch.setattr(server, "BASE_URL", BASE_URL)

    def start_with(other_origins=None):
        monkeypatch.setattr(fastmcp.settings, "http_allowed_origins", other_origins)
        with patch.object(storage, "persist_from_env"), \
             patch.object(server.mcp, "run") as run:
            server.main()
        options = run.call_args.kwargs
        app = server.mcp.http_app(
            host_origin_protection=options["host_origin_protection"],
            allowed_hosts=[PUBLIC_HOST],
            allowed_origins=options["allowed_origins"],
        )
        # The proxy receives HTTPS, but talks to the server in HTTP
        return TestClient(app, base_url=f"http://{PUBLIC_HOST}")

    return start_with


def send_form(web, origin):
    return web.post("/login", data={"rid": "unknown"}, headers={"Origin": origin})


def test_the_login_form_is_accepted_from_base_url(start):
    response = send_form(start(), BASE_URL)
    assert response.status_code == 400  # it reached the page: the request is unknown
    assert "expired" in response.text


@pytest.mark.parametrize("origin", [
    "https://evil.example.org",
    f"https://{PUBLIC_HOST}.evil.example.org",
    f"{BASE_URL}:8443",
    "null",
])
def test_other_origins_are_refused(start, origin):
    assert send_form(start(), origin).status_code == 403


def test_origins_of_the_settings_are_still_accepted(start):
    other = "https://other.example.com"
    web = start([other])
    assert send_form(web, other).status_code == 400
    assert send_form(web, BASE_URL).status_code == 400

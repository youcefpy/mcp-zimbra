"""The address the server listens on, and the protection that goes with it."""
from unittest.mock import patch

import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp_zimbra import config, server, storage


@pytest.mark.parametrize("host, protection", [("127.0.0.1", None), ("0.0.0.0", True)])
def test_the_host_header_is_always_checked(monkeypatch, host, protection):
    monkeypatch.setattr(server, "SERVER_HOST", host)
    monkeypatch.setattr(config, "IMAP_HOST", "imap.example.com")
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.com")
    with patch.object(storage, "persist_from_env"), patch.object(server.mcp, "run") as run:
        server.main()
    assert run.call_args.kwargs["host"] == host
    # None: FastMCP protects loopback addresses by itself
    assert run.call_args.kwargs["host_origin_protection"] is protection


@pytest.mark.parametrize("name", ["IMAP_HOST", "SMTP_HOST"])
def test_missing_mail_server_stops_the_start(monkeypatch, name):
    monkeypatch.setattr(config, "IMAP_HOST", "imap.example.com")
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(config, name, "")
    with patch.object(server.mcp, "run") as run, pytest.raises(SystemExit, match=name):
        server.main()
    run.assert_not_called()


@pytest.mark.parametrize("key, message", [
    (None, "Missing configuration: set ENCRYPTION_KEY"),
    ("", "Missing configuration: set ENCRYPTION_KEY"),
    ("generate-a-fernet-key", "Invalid ENCRYPTION_KEY"),  # value of .env-example
])
def test_unusable_encryption_key_stops_the_start(monkeypatch, key, message):
    monkeypatch.setattr(config, "IMAP_HOST", "imap.example.com")
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.com")
    monkeypatch.delenv("DATABASE_PATH", raising=False)  # sessions stay in memory
    monkeypatch.delenv("ENCRYPTION_KEY")
    if key is not None:
        monkeypatch.setenv("ENCRYPTION_KEY", key)
    with patch.object(server.mcp, "run") as run, pytest.raises(SystemExit) as stop:
        server.main()
    assert message in str(stop.value)
    assert not key or key not in str(stop.value)
    run.assert_not_called()


@pytest.mark.parametrize("trusted, seen", [
    (None, "172.17.0.1"),  # by default, everybody behind Docker looks the same
    ("172.17.0.1", "203.0.113.7"),
])
def test_forwarded_allow_ips_gives_the_real_address(monkeypatch, trusted, seen):
    """The login limit per address relies on this Uvicorn setting."""
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    if trusted:
        monkeypatch.setenv("FORWARDED_ALLOW_IPS", trusted)

    async def show_address(request):
        return PlainTextResponse(request.client.host)

    uvicorn_config = uvicorn.Config(Starlette(routes=[Route("/", show_address)]))
    uvicorn_config.load()
    web = TestClient(uvicorn_config.loaded_app, client=("172.17.0.1", 1234))
    # The first address was written by the visitor, the last one by the proxy
    headers = {"X-Forwarded-For": "198.51.100.1, 203.0.113.7"}
    assert web.get("/", headers=headers).text == seen

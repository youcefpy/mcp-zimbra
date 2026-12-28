import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull

from mcp_zimbra.auth import ZimbraAuth
from mcp_zimbra.storage import (
    PURGE_SECONDS,
    SESSION_MAX_AGE,
    Database,
    persist,
    persist_from_env,
)

ACCOUNT = ("user@example.com", "my-mailbox-password")


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())


@pytest.fixture
def server(tmp_path):
    """Start a new provider on the same file, as a restart does."""
    state = SimpleNamespace(now=1_800_000_000.0, path=tmp_path / "data" / "mcp.db")
    databases = []

    def start():
        for database in databases:
            database.close()
        databases.clear()
        provider = ZimbraAuth()
        databases.append(persist(provider, str(state.path), lambda: state.now))
        return provider

    state.start = start
    yield state
    for database in databases:
        database.close()


def new_client(client_id="test-client"):
    return OAuthClientInformationFull(
        client_id=client_id, redirect_uris=["http://localhost/callback"]
    )


def sign_in(provider, client, account=ACCOUNT):
    params = AuthorizationParams(
        state="abc",
        scopes=[],
        code_challenge="challenge",
        redirect_uri="http://localhost/callback",
        redirect_uri_provided_explicitly=True,
    )
    asyncio.run(provider.register_client(client))
    url = asyncio.run(provider.authorize(client, params))
    url = asyncio.run(provider.complete_authorization(url.split("rid=")[1], account))
    value = url.split("code=")[1].split("&")[0]
    code = asyncio.run(provider.load_authorization_code(client, value))
    return asyncio.run(provider.exchange_authorization_code(client, code))


def refresh(provider, client, value):
    token = asyncio.run(provider.load_refresh_token(client, value))
    return asyncio.run(provider.exchange_refresh_token(client, token, []))


def test_session_survives_a_restart(server):
    token = sign_in(server.start(), new_client())
    provider = server.start()
    assert asyncio.run(provider.load_access_token(token.access_token)) is not None
    assert provider.get_credentials(token.access_token) == ACCOUNT


def test_client_registration_survives_a_restart(server):
    sign_in(server.start(), new_client())
    assert asyncio.run(server.start().get_client("test-client")) == new_client()


def test_refresh_works_after_a_restart(server):
    old = sign_in(server.start(), new_client())
    new = refresh(server.start(), new_client(), old.refresh_token)
    provider = server.start()
    assert provider.get_credentials(new.access_token) == ACCOUNT
    assert asyncio.run(provider.load_access_token(old.access_token)) is None
    assert asyncio.run(provider.load_refresh_token(new_client(), old.refresh_token)) is None


def test_sign_out_is_permanent_and_keeps_other_sessions(server):
    provider = server.start()
    first = sign_in(provider, new_client("first"))
    second = sign_in(provider, new_client("second"))
    token = asyncio.run(provider.load_access_token(first.access_token))
    asyncio.run(provider.revoke_token(token))

    provider = server.start()
    assert first.access_token not in provider.accounts
    assert first.refresh_token not in provider.accounts
    assert first.refresh_token not in provider.refresh_tokens
    assert provider.get_credentials(second.access_token) == ACCOUNT


def test_file_contains_no_secret_in_clear(server):
    token = sign_in(server.start(), new_client())
    server.start()
    content = b"".join(file.read_bytes() for file in server.path.parent.iterdir())
    for secret in (*ACCOUNT, token.access_token, token.refresh_token):
        assert secret.encode() not in content


def test_another_key_opens_nothing(server, monkeypatch):
    token = sign_in(server.start(), new_client())
    monkeypatch.setenv("ENCRYPTION_KEY", Fernet.generate_key().decode())
    provider = server.start()
    assert asyncio.run(provider.load_access_token(token.access_token)) is None
    with pytest.raises(PermissionError):
        provider.get_credentials(token.access_token)
    # A new login still works
    token = sign_in(provider, new_client())
    assert provider.get_credentials(token.access_token) == ACCOUNT


def test_unused_session_is_deleted_but_the_client_stays(server):
    provider = server.start()
    token = sign_in(provider, new_client())
    server.now += SESSION_MAX_AGE + 1
    assert token.access_token not in provider.accounts
    assert token.refresh_token not in provider.refresh_tokens

    provider = server.start()
    server.now -= SESSION_MAX_AGE + 1
    assert token.access_token not in provider.accounts  # really deleted
    assert asyncio.run(provider.get_client("test-client")) is not None


def test_refreshed_session_is_kept(server):
    provider = server.start()
    token = sign_in(provider, new_client())
    for _ in range(3):
        server.now += SESSION_MAX_AGE * 0.9
        token = refresh(provider, new_client(), token.refresh_token)
    assert provider.get_credentials(token.access_token) == ACCOUNT


def test_expired_access_token_can_still_be_refreshed(server):
    provider = server.start()
    token = sign_in(provider, new_client())
    stored = provider.access_tokens[token.access_token]
    stored.expires_at = 1
    provider.access_tokens[token.access_token] = stored

    assert asyncio.run(provider.load_access_token(token.access_token)) is None
    new = refresh(provider, new_client(), token.refresh_token)
    assert provider.get_credentials(new.access_token) == ACCOUNT


def test_missing_key_stops_the_start(tmp_path, monkeypatch):
    monkeypatch.delenv("ENCRYPTION_KEY")
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"):
        persist(ZimbraAuth(), str(tmp_path / "mcp.db"))


def test_without_a_path_nothing_is_written(monkeypatch):
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    provider = ZimbraAuth()
    assert persist_from_env(provider) is None
    assert isinstance(provider.accounts, dict)


def test_old_sessions_are_deleted_without_any_activity(server, tmp_path):
    provider = ZimbraAuth()
    database = persist(provider, str(tmp_path / "idle.db"), lambda: server.now)
    sign_in(provider, new_client())
    count = "SELECT COUNT(*) FROM entries WHERE name = 'accounts'"
    try:
        database.purge_every(0.01)
        time.sleep(0.1)
        assert database.execute(count) == [(2,)]  # still valid

        server.now += SESSION_MAX_AGE + 1
        deadline = time.monotonic() + 5
        while database.execute(count) != [(0,)] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert database.execute(count) == [(0,)]
    finally:
        database.close()


def test_the_server_deletes_old_sessions_in_the_background(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "mcp.db"))
    with patch.object(Database, "purge_every") as purge_every:
        database = persist_from_env(ZimbraAuth())
    database.close()
    purge_every.assert_called_once_with(PURGE_SECONDS)

import asyncio

from mcp.server.auth.provider import AuthorizationParams

from mcp_zimbra.tests.account import ACCOUNT
from mcp_zimbra.tests.test_login import exchange, get_code


def new_login(provider, client, account):
    params = AuthorizationParams(
        state="s", scopes=[], code_challenge="c",
        redirect_uri="http://localhost/callback",
        redirect_uri_provided_explicitly=True,
    )
    rid = asyncio.run(provider.authorize(client, params)).split("rid=")[1]
    url = asyncio.run(provider.complete_authorization(rid, account))
    return exchange(provider, client, url.split("code=")[1].split("&")[0])


def test_revoking_a_token_removes_the_whole_session(provider, flow):
    client, rid = flow
    token = exchange(provider, client, get_code(provider, rid))
    access = asyncio.run(provider.load_access_token(token.access_token))
    asyncio.run(provider.revoke_token(access))
    assert token.access_token not in provider.accounts
    assert token.refresh_token not in provider.accounts


def test_revoking_one_session_keeps_the_other(provider, flow):
    client, _ = flow
    first = new_login(provider, client, ACCOUNT)
    second = new_login(provider, client, ACCOUNT)
    access = asyncio.run(provider.load_access_token(first.access_token))
    asyncio.run(provider.revoke_token(access))
    assert first.access_token not in provider.accounts
    assert provider.get_credentials(second.access_token) == ACCOUNT


def test_refreshing_leaves_no_old_credentials(provider, flow):
    client, rid = flow
    token = exchange(provider, client, get_code(provider, rid))
    for _ in range(3):
        old = provider.refresh_tokens[token.refresh_token]
        token = asyncio.run(provider.exchange_refresh_token(client, old, []))
    assert set(provider.accounts) == {token.access_token, token.refresh_token}
    assert provider.get_credentials(token.access_token) == ACCOUNT


def test_unused_code_is_forgotten_once_expired(provider, flow):
    client, rid = flow
    code = get_code(provider, rid)
    provider.auth_codes[code].expires_at = 0
    new_login(provider, client, ACCOUNT)
    assert code not in provider.auth_codes
    assert provider.code_accounts == {}

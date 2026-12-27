import os
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastmcp.server.auth.providers.in_memory import InMemoryOAuthProvider
from imap_tools import MailBox, MailboxLoginError
from mcp.server.auth.provider import AuthorizationCode, RefreshToken, RegistrationError
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyHttpUrl

from mcp_zimbra.config import (
    ALLOWED_REDIRECT_URIS,
    BASE_URL,
    IMAP_HOST,
    LOOPBACK_HOSTS,
    REQUEST_TTL_SECONDS,
)
from mcp_zimbra.crypto import decrypt, encrypt


def _extra_allowed_uris() -> set[str]:
    raw = os.getenv("ALLOWED_REDIRECT_URIS", "")
    return {uri.strip() for uri in raw.split(",") if uri.strip()}


def _is_allowed_redirect_uri(uri: str) -> bool:
    if uri in ALLOWED_REDIRECT_URIS | _extra_allowed_uris():
        return True
    parsed = urlparse(uri)
    return parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS


class ZimbraAuth(InMemoryOAuthProvider):

    def __init__(self, base_url: AnyHttpUrl | None = None):
        if base_url is None:
            base_url = AnyHttpUrl(BASE_URL)
        super().__init__(
            base_url=base_url,
            client_registration_options=ClientRegistrationOptions(enabled=True),
        )
        self.pending:dict[str,Any] = {}   # rid -> (client, params, expires_at)
        self.accounts:dict[str,tuple[str,str]] = {} # token -> (email, password)
        # code -> (email, password): in memory only, codes last a few minutes
        self.code_accounts:dict[str,tuple[str,str]] = {}

    def get_credentials(self, token: str) -> tuple[str, str]:
        """Return (email, plain password) for a token, or raise PermissionError."""
        stored = self.accounts.get(token)
        if stored is None:
            raise PermissionError("Unknown or expired token")
        email, encrypted = stored
        return email, decrypt(encrypted)

    async def register_client(self, client_info):
        uris = [str(uri) for uri in client_info.redirect_uris or []]
        if not uris or not all(_is_allowed_redirect_uri(uri) for uri in uris):
            raise RegistrationError(
                error="invalid_redirect_uri",
                error_description="Redirect URI not allowed",
            )
        await super().register_client(client_info)

    async def authorize(self, client, params):
        """Store the authorization request and return the login page URL."""
        now = time.time()

        # Drop expired requests so the registry does not grow forever
        self.pending = {
            rid: request
            for rid, request in self.pending.items()
            if request[2] > now
        }

        rid = secrets.token_urlsafe(32)
        self.pending[rid] = (client, params, now + REQUEST_TTL_SECONDS)

        base_url = str(self.base_url).rstrip("/")
        return f"{base_url}/login?rid={rid}"


    async def complete_authorization(self, rid, account:tuple[str,str]):
        """Create the authorization code once the credentials are verified.

        Returns the URL that redirects the user back to the assistant.
        """
        request = self.pending.pop(rid, None)  # single use
        if request is None or request[2] < time.time():
            raise ValueError("Unknown or expired authorization request")

        client, params, _ = request

        # The parent class creates the code, stores the PKCE challenge,
        # and builds the redirect URL (with `code` and `state`)
        redirect_url = await super().authorize(client, params)

        code = parse_qs(urlparse(redirect_url).query)["code"][0]
        # encrypt password before send store it to account
        
        email, password = account

        self._drop_expired_codes()
        self.code_accounts[code] = (email,encrypt(password))  # (email, password)

        return redirect_url
        
    def _drop_expired_codes(self) -> None:
        """Forget the passwords of the logins that were never finished."""
        now = time.time()
        for code in [c for c, v in self.auth_codes.items() if v.expires_at < now]:
            del self.auth_codes[code]
        self.code_accounts = {
            code: account
            for code, account in self.code_accounts.items()
            if code in self.auth_codes
        }

    async def exchange_authorization_code(self, client:OAuthClientInformationFull, authorization_code:AuthorizationCode):
        """Exchange the authorization code for access and refresh tokens."""
        # The parent validates the code (client, expiry) and creates the tokens
        token = await super().exchange_authorization_code(client, authorization_code)

        # The code is single use: remove it from our registry as well
        account = self.code_accounts.pop(authorization_code.code, None)
        if account is None:
            raise ValueError("No account is linked to this authorization code")

        self._link_tokens(account, token)
        return token

    def _link_tokens(self, account:tuple[str,str], token):
        """Link both tokens to the mailbox they give access to."""
        self.accounts[token.access_token] = account
        if token.refresh_token:
            self.accounts[token.refresh_token] = account

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ):
        """Issue new tokens and link them to the same mailbox."""
        # The parent forgets this link, so read it first
        old_access_token = self._refresh_to_access_map.get(refresh_token.token)

        # The parent validates the refresh token and creates the new tokens
        token = await super().exchange_refresh_token(client, refresh_token, scopes)

        if old_access_token is not None:
            self.accounts.pop(old_access_token, None)
        account = self.accounts.pop(refresh_token.token, None)
        if account is None:
            raise ValueError("No account is linked to this refresh token")

        self._link_tokens(account, token)
        return token

    async def revoke_token(self, token):
        """Revoke a token and delete the whole session's stored credentials."""
        stored = self.accounts.get(token.token)
        await super().revoke_token(token)
        if stored is not None:
            for key in [k for k, v in self.accounts.items() if v == stored]:
                del self.accounts[key]

    async def load_access_token(self, token: str):
        """Return the token if it is valid, but keep the session if it expired."""
        stored = self.access_tokens.get(token)
        if stored is None:
            return None
        if stored.expires_at is not None and stored.expires_at < time.time():
            return None
        return stored

def verify_credentials(email, password) -> bool:
    """Return True if OVH Accept this email and password via IMAP """ 
    try :
        with MailBox(host=IMAP_HOST,timeout=10).login(email,password):
            return True
    except MailboxLoginError:
        return False

import os
import re
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastmcp.server.auth.providers.in_memory import InMemoryOAuthProvider
from fastmcp.server.dependencies import get_http_request
from imap_tools import MailboxLoginError
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyHttpUrl, BaseModel

from mcp_zimbra.config import (
    ALLOWED_REDIRECT_URIS,
    BASE_URL,
    IMAP_HOST,
    LOOPBACK_HOSTS,
    MAX_REGISTRATIONS,
    REQUEST_TTL_SECONDS,
)
from mcp_zimbra.connection import MailBox
from mcp_zimbra.crypto import decrypt, encrypt
from mcp_zimbra.ratelimit import FailureLimiter

# An assistant that nobody signed in with for this long is forgotten
UNUSED_CLIENT_MAX_AGE = 7 * 24 * 3600

registration_limiter = FailureLimiter(
    max_failures=MAX_REGISTRATIONS, window_seconds=3600
)

# Anyone can start a login, without a password, and each one stays in memory until it
# expires: limit their size, their number for each address, and their total
MAX_REQUEST_CHARS = 10_000
MAX_PENDING = 2000
authorize_limiter = FailureLimiter(max_failures=100, window_seconds=REQUEST_TTL_SECONDS)

# Login refusals that say nothing about the password (RFC 5530)
TEMPORARY_REFUSALS = re.compile(
    r"UNAVAILABLE|INUSE|LIMIT|SERVERBUG|CONTACTADMIN|TEMPORAR|TOO MANY", re.IGNORECASE
)


def _client_address() -> str | None:
    """Return the address of the current HTTP request, if there is one."""
    try:
        request = get_http_request()
    except RuntimeError:
        return None
    return request.client.host if request.client else "unknown"


def _is_too_large(value: BaseModel) -> bool:
    return len(value.model_dump_json()) > MAX_REQUEST_CHARS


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
            revocation_options=RevocationOptions(enabled=True),
        )
        self.pending:dict[str,Any] = {}   # rid -> (client, params, expires_at)
        self.accounts:dict[str,tuple[str,str]] = {} # token -> (email, password)
        # code -> (email, password): in memory only, codes last a few minutes
        self.code_accounts:dict[str,tuple[str,str]] = {}
        # client_id -> registration time, until somebody signs in with it
        self.unused_clients:dict[str,float] = {}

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
        if _is_too_large(client_info):
            raise RegistrationError(
                error="invalid_client_metadata",
                error_description="Client metadata too large",
            )
        # Anyone can register, without a password: do not let them fill the storage
        address = _client_address()
        if address is not None:
            if registration_limiter.is_blocked(address):
                raise RegistrationError(
                    error="invalid_client_metadata",
                    error_description="Too many registrations. Try again later.",
                )
            registration_limiter.record_failure(address)
        self._drop_unused_clients()
        await super().register_client(client_info)
        self.unused_clients[client_info.client_id] = time.time()

    def _drop_unused_clients(self) -> None:
        oldest = time.time() - UNUSED_CLIENT_MAX_AGE
        for client_id, registered_at in list(self.unused_clients.items()):
            if registered_at < oldest:
                self.clients.pop(client_id, None)
                self.unused_clients.pop(client_id, None)

    async def authorize(self, client, params):
        """Store the authorization request and return the login page URL."""
        if _is_too_large(client) or _is_too_large(params):
            raise AuthorizeError(
                error="invalid_request", error_description="Request too large"
            )
        now = time.time()

        # Drop expired requests so the registry does not grow forever
        self.pending = {
            rid: request
            for rid, request in self.pending.items()
            if request[2] > now
        }

        address = _client_address()
        if len(self.pending) >= MAX_PENDING or (
            address is not None and authorize_limiter.is_blocked(address)
        ):
            raise AuthorizeError(
                error="temporarily_unavailable",
                error_description="Too many login requests. Try again later.",
            )
        if address is not None:
            authorize_limiter.record_failure(address)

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
        self.unused_clients.pop(client.client_id, None)  # used: keep it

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
        self._forget_account(stored)

    def close_session(self, access_token: str) -> None:
        """Same as revoke_token, for the tools: they only know the access token."""
        stored = self.accounts.get(access_token)
        self._revoke_internal(access_token_str=access_token)
        self._forget_account(stored)

    def _forget_account(self, stored: tuple[str, str] | None) -> None:
        # The encrypted password is different for each login, so this only
        # matches the tokens of one session
        if stored is not None:
            for key in [k for k, v in list(self.accounts.items()) if v == stored]:
                self.accounts.pop(key, None)

    async def load_access_token(self, token: str):
        """Return the token if it is valid, but keep the session if it expired."""
        stored = self.access_tokens.get(token)
        if stored is None:
            return None
        if stored.expires_at is not None and stored.expires_at < time.time():
            return None
        return stored

def verify_credentials(email, password) -> bool:
    """Return True if OVH Accept this email and password via IMAP

    Raise MailboxLoginError if the server refuses all logins for now.
    """
    try :
        with MailBox(host=IMAP_HOST,timeout=10).login(email,password):
            return True
    except MailboxLoginError as error:
        if TEMPORARY_REFUSALS.search(str(error)):
            raise
        return False

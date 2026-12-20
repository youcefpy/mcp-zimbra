from fastmcp.server.dependencies import get_access_token

from mcp_zimbra.auth import ZimbraAuth

auth = ZimbraAuth()

def _get_credentials() -> tuple[str, str]:
    """Return (email, password) of the user who owns the current access token."""
    token = get_access_token()
    if token is None:
        raise PermissionError("Authentication required")

    account = auth.accounts.get(token.token)
    if account is None:
        raise PermissionError("Unknown or expired token")
    return account
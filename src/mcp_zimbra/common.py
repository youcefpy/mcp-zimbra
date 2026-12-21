import base64
import binascii

from fastmcp.server.dependencies import get_access_token

from mcp_zimbra.auth import ZimbraAuth
from mcp_zimbra.config import FILENAME_PATTERN, MAX_ATTACHMENT_BYTES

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



def _decode_attachment(
    attachment_base64: str | None, attachment_name: str | None
) -> tuple[bytes, str] | None:
    """Validate the optional attachment and return (content, filename)."""
    if attachment_base64 is None:
        return None
    if not attachment_name or not FILENAME_PATTERN.match(attachment_name):
        raise ValueError("A valid attachment_name is required")
    try:
        content = base64.b64decode(attachment_base64, validate=True)
    except binascii.Error as error:
        raise ValueError("attachment_base64 is not valid base64") from error
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise ValueError("The attachment is too large (5 MB maximum)")
    return content, attachment_name
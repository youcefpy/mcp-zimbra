from mcp_zimbra.common import _close_session


def sign_out() -> dict:
    """Sign out of the mailbox and delete the password saved on this server.

    Only use it when the user explicitly asks to sign out or disconnect. The
    user has to sign in again to use the mailbox. No email is deleted.
    """
    _close_session()
    return {"status": "signed_out"}

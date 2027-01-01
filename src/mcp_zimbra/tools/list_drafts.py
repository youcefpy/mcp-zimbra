from mcp_zimbra.common import _get_credentials, _list_folder
from mcp_zimbra.config import MAX_LIMIT


def list_drafts(limit: int = 10) -> dict:
    """List the newest messages of the Drafts folder (no body), and how many it contains.

    Nothing is deleted or marked as read. read_email only reads the inbox: it
    cannot open these messages.
    """
    email_address, password = _get_credentials()
    limit = max(1, min(limit, MAX_LIMIT))
    folder, uids, messages = _list_folder(
        email_address, password, "\\Drafts", limit
    )
    return {
        "folder": folder,
        "total": len(uids),
        # No uid: read_email would open the inbox message with the same number
        "messages": [
            {
                "date": message.date.isoformat(),
                "sender": message.from_,
                "to": list(message.to),
                "subject": message.subject,
            }
            for message in messages
        ],
    }

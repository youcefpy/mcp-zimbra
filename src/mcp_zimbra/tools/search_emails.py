from datetime import date

from imap_tools import AND

from mcp_zimbra.common import _filters, _get_credentials
from mcp_zimbra.config import IMAP_HOST, MAX_LIMIT
from mcp_zimbra.connection import MailBox


def search_emails(
    text: str | None = None,
    sender: str | None = None,
    since: date | None = None,
    limit: int = 10,
) -> list[dict]:
    """Search the inbox and return message summaries (no body).

    Without any filter, returns the most recently received messages.
    Messages are not marked as read.
    """
    filters = _filters(text=text, from_=sender, date_gte=since)
    email, password = _get_credentials()
    limit = max(1, min(limit, MAX_LIMIT))

    criteria = AND(**filters) if filters else "ALL"

    with MailBox(IMAP_HOST, timeout=10).login(email, password) as mailbox:
        messages = mailbox.fetch(
            criteria,
            charset="UTF-8",
            limit=limit,
            reverse=True,
            mark_seen=False,
            headers_only=True,
        )
        return [
            {
                "uid": message.uid,
                "date": message.date.isoformat(),
                "sender": message.from_,
                "subject": message.subject,
            }
            for message in messages
        ]



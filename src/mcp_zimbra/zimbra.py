from datetime import date
from typing import Any

from fastmcp.server.dependencies import get_access_token
from imap_tools import AND, MailBox

from mcp_zimbra.config import IMAP_HOST
from mcp_zimbra.login import auth

MAX_LIMIT = 50


def _get_credentials() -> tuple[str, str]:
    """Return (email, password) of the user who owns the current access token."""
    token = get_access_token()
    if token is None:
        raise PermissionError("Authentication required")

    account = auth.accounts.get(token.token)
    if account is None:
        raise PermissionError("Unknown or expired token")
    return account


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
    email, password = _get_credentials()
    limit = max(1, min(limit, MAX_LIMIT))

    filters:dict[str,Any] = {}
    if text:
        filters["text"] = text
    if sender:
        filters["from_"] = sender
    if since:
        filters["date_gte"] = since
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

async def list_emails():
    ...

async def read_email():
    ...
async def create_draft():
    ...

async def send_email(to:str,object:str,subject):
    ...

import asyncio
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from mcp_zimbra.common import EMAIL_PATTERN, _find_folder, _get_credentials
from mcp_zimbra.config import IMAP_HOST
from mcp_zimbra.connection import MailBox

DRAFT_FLAG = "\\Draft"


def _save_draft(email_address: str, password: str, message: EmailMessage) -> str:
    with MailBox(IMAP_HOST, timeout=10).login(email_address, password) as mailbox:
        folder = _find_folder(mailbox, "\\Drafts")
        mailbox.append(message.as_bytes(), folder=folder, flag_set=[DRAFT_FLAG])
    return folder


async def create_draft(to: str, subject: str, body: str) -> dict:
    """Save a draft in the Drafts folder.

    Use it to prepare a message for the user to review and send themselves.
    To send the draft later, if the user asks for it, use send_draft with the returned draft_id.
    """
    if not EMAIL_PATTERN.fullmatch(to):
        raise ValueError("Invalid recipient: provide exactly one email address")
    if "\n" in subject or "\r" in subject:
        raise ValueError("The subject must be on a single line")
    email_address, password = _get_credentials()

    message = EmailMessage()
    message["From"] = email_address
    message["To"] = to
    message["Date"] = formatdate(localtime=True)
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=email_address.rpartition("@")[2])
    message.set_content(body)
    folder = await asyncio.to_thread(_save_draft, email_address, password, message)

    return {
        "status": "draft_saved",
        "folder": folder,
        "to": to,
        "subject": subject,
        "draft_id": message["Message-ID"],
    }

import asyncio
from email.message import EmailMessage
from email.utils import make_msgid

from imap_tools import MailBox

from mcp_zimbra.common import EMAIL_PATTERN, _get_credentials
from mcp_zimbra.config import IMAP_HOST

DRAFT_FLAG = "\\Draft"
FALLBACK_NAMES = {"drafts", "brouillons"}


def _find_drafts_folder(mailbox) -> str:
    folders = list(mailbox.folder.list())
    for folder in folders:  # the server tells us which folder is for drafts
        if "\\Drafts" in folder.flags:
            return folder.name
    for folder in folders:  # otherwise guess from the usual names
        if folder.name.lower() in FALLBACK_NAMES:
            return folder.name
    raise RuntimeError("Drafts folder not found on this mailbox")


def _save_draft(email_address: str, password: str, message: EmailMessage) -> str:
    with MailBox(IMAP_HOST, timeout=10).login(email_address, password) as mailbox:
        folder = _find_drafts_folder(mailbox)
        mailbox.append(message.as_bytes(), folder=folder, flag_set=[DRAFT_FLAG])
    return folder


async def create_draft(to: str, subject: str, body: str) -> dict:
    """Save a draft in the Drafts folder.

    Use it to prepare a message for the user to review and send themselves.
    To send the draft later, if the user asks for it, use send_draft with the returned draft_id.
    """
    if not EMAIL_PATTERN.match(to):
        raise ValueError("Invalid recipient: provide exactly one email address")
    if "\n" in subject or "\r" in subject:
        raise ValueError("The subject must be on a single line")
    email_address, password = _get_credentials()

    message = EmailMessage()
    message["From"] = email_address
    message["To"] = to
    message["Subject"] = subject
    message["Message-ID"] = make_msgid(domain=email_address.split("@")[1])
    message.set_content(body)
    folder = await asyncio.to_thread(_save_draft, email_address, password, message)

    return {
        "status": "draft_saved",
        "folder": folder,
        "to": to,
        "subject": subject,
        "draft_id": message["Message-ID"],
    }

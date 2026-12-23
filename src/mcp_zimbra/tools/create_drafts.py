import re
from email.message import EmailMessage

from imap_tools import MailBox

from mcp_zimbra.common import _decode_attachment, _get_credentials
from mcp_zimbra.config import IMAP_HOST
from mcp_zimbra.uploads import upload_store

DRAFT_FLAG = "\\Draft"
FALLBACK_NAMES = {"drafts", "brouillons"}
EMAIL_PATTERN = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


def _find_drafts_folder(mailbox) -> str:
    folders = list(mailbox.folder.list())
    for folder in folders:  # the server tells us which folder is for drafts
        if "\\Drafts" in folder.flags:
            return folder.name
    for folder in folders:  # otherwise guess from the usual names
        if folder.name.lower() in FALLBACK_NAMES:
            return folder.name
    raise RuntimeError("Drafts folder not found on this mailbox")


def create_draft(to: str, subject: str, body: str, 
    attachment_base64: str | None = None,
    attachment_name: str | None = None,
    attachment_id: str | None = None) -> dict:
    """Save a draft in the Drafts folder. The email is NOT sent.

    Use it to prepare a message for the user to review and send themselves.
    """
    if not EMAIL_PATTERN.match(to):
        raise ValueError("Invalid recipient: provide exactly one email address")
    if "\n" in subject or "\r" in subject:
        raise ValueError("The subject must be on a single line")
    attachment = _decode_attachment(attachment_base64, attachment_name)


    email_address, password = _get_credentials()
    if attachment_id is not None:
        attachment = upload_store.get(attachment_id, email_address)

    message = EmailMessage()
    message["From"] = email_address
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    if attachment_id is not None:
        upload_store.discard(attachment_id)


    with MailBox(IMAP_HOST, timeout=10).login(email_address, password) as mailbox:
        folder = _find_drafts_folder(mailbox)
        mailbox.append(message.as_bytes(), folder=folder, flag_set=[DRAFT_FLAG])

    return {"status": "draft_saved", "folder": folder, "to": to, "subject": subject}
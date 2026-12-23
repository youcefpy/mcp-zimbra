import asyncio
import base64
import binascii
import hashlib
from typing import Any

from fastmcp import Context
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.elicitation import AcceptedElicitation
from imap_tools import AND, MailBox
from mcp.types import ElicitRequest, ElicitRequestFormParams, InputRequiredResult
from mcp.types.version import MODERN_PROTOCOL_VERSIONS
from mcp_types import ElicitResult

from mcp_zimbra.auth import ZimbraAuth
from mcp_zimbra.config import (
    CANCEL,
    CHUNK,
    DELETE,
    FILENAME_PATTERN,
    FOLDER_NAMES,
    IMAP_HOST,
    MAX_ATTACHMENT_BYTES,
    MAX_BATCH,
    MAX_SHOWN,
)

auth = ZimbraAuth()

def _get_credentials() -> tuple[str, str]:
    token = get_access_token()
    if token is None:
        raise PermissionError("Authentication required")
    return auth.get_credentials(token.token)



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






def _find_folder(mailbox: Any, flag: str) -> str:
    folders = list(mailbox.folder.list())
    for folder in folders:
        if flag in folder.flags:
            return folder.name
    for folder in folders:
        if folder.name.lower() in FOLDER_NAMES[flag]:
            return folder.name
    raise RuntimeError(f"Folder not found: {flag}")
 
 
def _search(
    email_address: str,
    password: str,
    folder_flag: str | None,
    filters: dict[str, Any],
) -> tuple[str, list[Any]]:
    with MailBox(IMAP_HOST, timeout=10).login(email_address, password) as mailbox:
        folder = _find_folder(mailbox, folder_flag) if folder_flag else "INBOX"
        mailbox.folder.set(folder)
        messages = list(
            mailbox.fetch(
                AND(**filters) if filters else "ALL",
                charset="UTF-8",
                reverse=True,
                mark_seen=False,
                headers_only=True,
                limit=MAX_BATCH + 1,
            )
        )
    # IMAP matches parts of addresses: keep exact addresses only
    sender, recipient = filters.get("from_"), filters.get("to")
    if sender:
        messages = [m for m in messages if m.from_.lower() == sender.lower()]
    if recipient:
        messages = [
            m for m in messages if recipient.lower() in (a.lower() for a in m.to)
        ]
    return folder, messages
 
 
def _move_to_trash(
    email_address: str, password: str, folder: str, uids: list[str]
) -> None:
    with MailBox(IMAP_HOST, timeout=10).login(email_address, password) as mailbox:
        trash = _find_folder(mailbox, "\\Trash")
        mailbox.folder.set(folder)
        mailbox.move(uids, trash)
 
 
def _question_delete_trash(folder: str, messages: list[Any], more: bool) -> str:
    lines = [f"Move {len(messages)} message(s) from {folder} to the Trash?"]
    if more:
        lines.append(f"More messages match: only the newest {MAX_BATCH} are listed.")
    for message in messages[:MAX_SHOWN]:
        # One line per message, so that a subject cannot fake extra lines
        subject = " ".join(message.subject.split())[:80]
        people = f"{message.from_} -> {', '.join(message.to)}"
        lines.append(f"- {message.date:%d/%m/%Y} | {people} | {subject}")
    if len(messages) > MAX_SHOWN:
        lines.append(f"- and {len(messages) - MAX_SHOWN} more")
    return "\n".join(lines)
 
 
async def _confirm(
    ctx: Context, question: str, fingerprint: str
) -> bool | InputRequiredResult:
    """Return True or False, or the question the client still has to answer."""
    request = ctx.request_context
    if request is None:
        raise RuntimeError("No request context")
 
    if request.protocol_version not in MODERN_PROTOCOL_VERSIONS:
        result = await ctx.elicit(question, response_type=[DELETE, CANCEL])
        return isinstance(result, AcceptedElicitation) and result.data == DELETE
 
    answer = (ctx.input_responses or {}).get("confirm")
    # The fingerprint ties the answer to the exact messages that were shown
    if answer is not None and ctx.request_state == fingerprint:
        return (
            isinstance(answer, ElicitResult)
            and answer.action == "accept"
            and (answer.content or {}).get("choice") == DELETE
        )
    schema = {
        "type": "object",
        "properties": {"choice": {"type": "string", "enum": [DELETE, CANCEL]}},
        "required": ["choice"],
    }
    params = ElicitRequestFormParams(message=question, requested_schema=schema)
    return InputRequiredResult(
        input_requests={"confirm": ElicitRequest(params=params)},
        request_state=fingerprint,
    )
 
 
async def _delete(
    ctx: Context, folder_flag: str | None, filters: dict[str, Any]
) -> dict | InputRequiredResult:
    email_address, password = _get_credentials()
    folder, messages = await asyncio.to_thread(
        _search, email_address, password, folder_flag, filters
    )
    if not messages:
        return {"status": "nothing_found", "deleted": 0}
 
    batch = messages[:MAX_BATCH]
    more = len(messages) > MAX_BATCH
    uids = [message.uid for message in batch]
    fingerprint = hashlib.sha256("|".join([folder, *uids]).encode()).hexdigest()
 
    confirmed = await _confirm(ctx, _question_delete_trash(folder, batch, more), fingerprint)
    if isinstance(confirmed, InputRequiredResult):
        return confirmed
    if not confirmed:
        return {"status": "cancelled", "deleted": 0}
 
    await asyncio.to_thread(_move_to_trash, email_address, password, folder, uids)
    return {"status": "moved_to_trash", "deleted": len(uids), "more_remaining": more}
 
 
def _filters(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value}



def _list_trash(email_address: str, password: str) -> tuple[list[str], list[Any]]:
    """Return the uids of the whole Trash, and the newest messages to show."""
    with MailBox(IMAP_HOST, timeout=30).login(email_address, password) as mailbox:
        mailbox.folder.set(_find_folder(mailbox, "\\Trash"))
        uids = mailbox.uids("ALL")
        if not uids:
            return [], []
        shown = list(
            mailbox.fetch(
                AND(uid=uids[-MAX_SHOWN:]),
                reverse=True,
                mark_seen=False,
                headers_only=True,
            )
        )
    return uids, shown


def _delete_forever(email_address: str, password: str, uids: list[str]) -> None:
    with MailBox(IMAP_HOST, timeout=30).login(email_address, password) as mailbox:
        mailbox.folder.set(_find_folder(mailbox, "\\Trash"))
        mailbox.delete(uids, chunks=CHUNK)


def _question(total: int, shown: list[Any]) -> str:
    lines: list[str] = [
        f"PERMANENTLY delete the {total} message(s) in the Trash?",
        "This cannot be undone.",
    ]
    for message in shown:
        # One line per message, so that a subject cannot fake extra lines
        subject = " ".join(message.subject.split())[:80]
        lines.append(f"- {message.date:%d/%m/%Y} | {message.from_} | {subject}")
    if total > len(shown):
        lines.append(f"- and {total - len(shown)} more")
    return "\n".join(lines)
import asyncio
import functools
import hashlib
import inspect
import logging
import re
import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import islice
from smtplib import SMTPAuthenticationError
from typing import Any

from fastmcp import Context
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.elicitation import AcceptedElicitation
from imap_tools import AND, MailboxLoginError
from mcp.types import ElicitRequest, ElicitRequestFormParams, InputRequiredResult
from mcp.types.version import MODERN_PROTOCOL_VERSIONS
from mcp_types import ElicitResult

from mcp_zimbra.auth import TEMPORARY_REFUSALS, ZimbraAuth
from mcp_zimbra.config import (
    CANCEL,
    CHUNK,
    CONFIRM_KEY,
    DELETE,
    FOLDER_NAMES,
    IMAP_HOST,
    MAX_BATCH,
    MAX_SHOWN,
    PREVIEW_CHARS,
    REQUEST_TTL_SECONDS,
)
from mcp_zimbra.connection import MailBox

logger = logging.getLogger(__name__)
auth = ZimbraAuth()

# One plain address; use fullmatch. The email library reads quotes, comments, groups
# and encoded words (=?utf-8?q?...?=): with them, an email could go to another address
# than the one the user confirmed.
_PART = r'[^@\s,;:<>()\[\]"\\]+'
EMAIL_PATTERN = re.compile(rf"(?=[!-~]{{1,254}}\Z)(?!.*=\?){_PART}@{_PART}\.{_PART}")

CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


def _has_control_characters(value: str) -> bool:
    """A line break would let a value add its own commands to an IMAP request."""
    return CONTROL_CHARACTERS.search(value) is not None


def _preview(body: str) -> str:
    """Text shown in a confirmation: never hide the end without saying so."""
    hidden = len(body) - PREVIEW_CHARS
    if hidden <= 0:
        return body
    # Before the text, so that the text cannot push it out of sight or fake it
    return (
        f"WARNING: the last {hidden} of {len(body)} characters are NOT shown here.\n\n"
        f"{body[:PREVIEW_CHARS]}..."
    )


def _get_credentials() -> tuple[str, str]:
    token = get_access_token()
    if token is None:
        raise PermissionError("Authentication required")
    return auth.get_credentials(token.token)



def _close_session() -> None:
    """Forget the password and the tokens of the current session."""
    token = get_access_token()
    if token is not None:
        auth.close_session(token.token)


@contextmanager
def _clear_login_errors() -> Iterator[None]:
    try:
        yield
    except MailboxLoginError as error:
        if TEMPORARY_REFUSALS.search(str(error)):
            raise RuntimeError(
                "The mail server refuses logins for now; try again later"
            ) from error
        # Trying again with the same password could lock the mailbox. Without a
        # session, the assistant has to show the login page again.
        _close_session()
        raise PermissionError(
            "The mailbox refused the saved password, so this session was closed. "
            "Ask the user to reconnect this connector and sign in again"
        ) from error
    except SMTPAuthenticationError as error:
        if 400 <= error.smtp_code < 500:  # temporary, such as 454 (RFC 4954)
            raise RuntimeError(
                "The mail server refuses logins for now, so nothing was sent; "
                "try again later"
            ) from error
        raise PermissionError(
            "The mail server refused the login, so nothing was sent. If the mailbox "
            "password changed, ask the user to reconnect this connector"
        ) from error


def with_clear_login_errors(tool: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a tool, to handle a password that the mail server refuses."""
    if inspect.iscoroutinefunction(tool):

        @functools.wraps(tool)
        async def async_tool(*args: Any, **kwargs: Any) -> Any:
            with _clear_login_errors():
                return await tool(*args, **kwargs)

        return async_tool

    @functools.wraps(tool)
    def sync_tool(*args: Any, **kwargs: Any) -> Any:
        with _clear_login_errors():
            return tool(*args, **kwargs)

    return sync_tool


def _find_folder(mailbox: Any, flag: str) -> str:
    folders = list(mailbox.folder.list())
    for folder in folders:
        if flag in folder.flags:
            return folder.name

    # Otherwise guess from the usual names, from the most to the least certain:
    # "Trash", then "INBOX.Trash", then "Mail/Trash"
    usual_names = {name.lower() for name in FOLDER_NAMES[flag]}
    top, inbox, nested = [], [], []
    for folder in folders:
        parts = folder.name.split(folder.delim) if folder.delim else [folder.name]
        if parts[-1].lower() not in usual_names:
            continue
        if len(parts) == 1:
            top.append(folder.name)
        elif len(parts) == 2 and parts[0].upper() == "INBOX":
            inbox.append(folder.name)
        else:
            nested.append(folder.name)
    if top or inbox:
        return (top or inbox)[0]
    name = flag.removeprefix("\\")
    if len(nested) > 1:  # a wrong guess could delete the user's own folder
        raise RuntimeError(f"Several folders could be {name}: {', '.join(nested)}")
    if nested:
        return nested[0]
    raise RuntimeError(f"{name} folder not found on this mailbox")
 
 
def _has_exact_addresses(message: Any, filters: dict[str, Any]) -> bool:
    """IMAP matches parts of addresses: keep exact addresses only."""
    sender, recipient = filters.get("from_"), filters.get("to")
    if sender and message.from_.lower() != sender.lower():
        return False
    return not recipient or recipient.lower() in (a.lower() for a in message.to)


def _search(
    email_address: str,
    password: str,
    folder_flag: str | None,
    filters: dict[str, Any],
) -> tuple[str, list[Any]]:
    with MailBox(IMAP_HOST, timeout=10).login(email_address, password) as mailbox:
        folder = _find_folder(mailbox, folder_flag) if folder_flag else "INBOX"
        mailbox.folder.set(folder)
        found = mailbox.fetch(
            AND(**filters) if filters else "ALL",
            charset="UTF-8",
            reverse=True,
            mark_seen=False,
            headers_only=True,
        )
        # fetch() downloads one message at a time, so the limit comes after the
        # exact match: otherwise, similar addresses could use it all
        exact = (m for m in found if _has_exact_addresses(m, filters))
        messages = list(islice(exact, MAX_BATCH + 1))
    return folder, messages
 
 
def _uid_expunge(mailbox: Any, uids: list[str]) -> bool:
    """Tell if the server can remove only these messages from the current folder.

    Otherwise, removing them also removes for good all the messages that another
    mail app marked as deleted: refuse if there are any.
    """
    if "UIDPLUS" in mailbox.client.capabilities:
        return True
    if set(mailbox.uids(AND(deleted=True))) - set(uids):
        raise RuntimeError(
            "Nothing was done: other messages of this folder are marked as deleted by "
            "another mail app, and this mail server would remove them for good too"
        )
    return False


def _move_to_trash(
    email_address: str, password: str, folder: str, uids: list[str]
) -> None:
    with MailBox(IMAP_HOST, timeout=10).login(email_address, password) as mailbox:
        trash = _find_folder(mailbox, "\\Trash")
        mailbox.folder.set(folder)
        # With MOVE, the server never removes anything else
        safe = "MOVE" in mailbox.client.capabilities or _uid_expunge(mailbox, uids)
        mailbox.move(uids, trash, uid_expunge=safe)
 
 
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
 

# ticket -> (fingerprint, expired_at): questions that wait for an answer
_pending_confirmations: dict[str, tuple[str, float]] = {}


def _new_ticket(fingerprint: str) -> str:
    """Remember what the user is asked to confirm, and forget the old questions."""
    now = time.time()
    for ticket, (_, expired_at) in list(_pending_confirmations.items()):
        if expired_at < now:
            del _pending_confirmations[ticket]
    ticket = secrets.token_urlsafe(32)
    _pending_confirmations[ticket] = (fingerprint, now + REQUEST_TTL_SECONDS)
    return ticket


def _use_ticket(ticket: str | None, fingerprint: str) -> bool:
    """Tell if the answer is about this question. A ticket only works once.

    Otherwise, a request sent again by the client could send an email twice.
    """
    expected, expired_at = _pending_confirmations.pop(ticket or "", ("", 0.0))
    return expected == fingerprint and expired_at > time.time()

 
async def _confirm(
    ctx: Context, question: str, fingerprint: str, accept: str
) -> bool | InputRequiredResult:
    """Ask the user, the way the connection allows it.

    Return True only if the user picked accept, or the question the client still
    has to answer. The fingerprint identifies exactly what is confirmed.
    """
    request = ctx.request_context
    if request is None:
        raise RuntimeError("No request context, so nothing was done")

    if request.protocol_version not in MODERN_PROTOCOL_VERSIONS:
        try:
            result = await ctx.elicit(question, response_type=[accept, CANCEL])
        except Exception as error:
            logger.exception("Elicitation failed")
            raise RuntimeError(
                "Could not ask for confirmation, so nothing was done"
            ) from error
        return isinstance(result, AcceptedElicitation) and result.data == accept

    answer = (ctx.input_responses or {}).get(CONFIRM_KEY)
    # An answer about something else than what is shown now: ask again
    if answer is not None and _use_ticket(ctx.request_state, fingerprint):
        return (
            isinstance(answer, ElicitResult)
            and answer.action == "accept"
            and (answer.content or {}).get("choice") == accept
        )
    schema = {
        "type": "object",
        "properties": {"choice": {"type": "string", "enum": [accept, CANCEL]}},
        "required": ["choice"],
    }
    params = ElicitRequestFormParams(message=question, requested_schema=schema)
    return InputRequiredResult(
        input_requests={CONFIRM_KEY: ElicitRequest(params=params)},
        request_state=_new_ticket(fingerprint),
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
 
    question = _question_delete_trash(folder, batch, more)
    confirmed = await _confirm(ctx, question, fingerprint, DELETE)
    if isinstance(confirmed, InputRequiredResult):
        return confirmed
    if not confirmed:
        return {"status": "cancelled", "deleted": 0}
 
    await asyncio.to_thread(_move_to_trash, email_address, password, folder, uids)
    return {"status": "moved_to_trash", "deleted": len(uids), "more_remaining": more}
 
 
def _filters(**values: Any) -> dict[str, Any]:
    """Keep the filters that are set, and refuse the ones that are unsafe."""
    for value in values.values():
        if isinstance(value, str) and _has_control_characters(value):
            raise ValueError("Each value must be on a single line")
    return {key: value for key, value in values.items() if value}



def _list_folder(
    email_address: str, password: str, flag: str, limit: int = MAX_SHOWN
) -> tuple[str, list[str], list[Any]]:
    """Return the folder with this flag, all its uids, and its newest messages."""
    with MailBox(IMAP_HOST, timeout=30).login(email_address, password) as mailbox:
        folder = _find_folder(mailbox, flag)
        mailbox.folder.set(folder)
        uids = mailbox.uids("ALL")
        if not uids:
            return folder, [], []
        shown = list(
            mailbox.fetch(
                AND(uid=uids[-limit:]),
                reverse=True,
                mark_seen=False,
                headers_only=True,
            )
        )
    return folder, uids, shown


def _delete_forever(
    email_address: str, password: str, folder: str, uids: list[str]
) -> None:
    with MailBox(IMAP_HOST, timeout=30).login(email_address, password) as mailbox:
        mailbox.folder.set(folder)
        mailbox.delete(uids, chunks=CHUNK, uid_expunge=_uid_expunge(mailbox, uids))


def _question(folder: str, total: int, shown: list[Any]) -> str:
    lines: list[str] = [
        f"PERMANENTLY delete the {total} message(s) in the Trash ({folder})?",
        "This cannot be undone.",
    ]
    for message in shown:
        # One line per message, so that a subject cannot fake extra lines
        subject = " ".join(message.subject.split())[:80]
        lines.append(f"- {message.date:%d/%m/%Y} | {message.from_} | {subject}")
    if total > len(shown):
        lines.append(f"- and {total - len(shown)} more")
    return "\n".join(lines)
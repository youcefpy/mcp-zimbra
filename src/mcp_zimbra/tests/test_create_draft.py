import asyncio
import email
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mcp_zimbra import common
from mcp_zimbra.crypto import encrypt
from mcp_zimbra.login import auth
from mcp_zimbra.tests.account import ACCOUNT
from mcp_zimbra.tools import create_drafts

FOLDERS = [
    SimpleNamespace(name="INBOX", delim="/", flags=("\\HasNoChildren",)),
    SimpleNamespace(name="Brouillons", delim="/", flags=("\\HasNoChildren", "\\Drafts")),
]


def create_draft(to, subject, body):
    return asyncio.run(create_drafts.create_draft(to, subject, body))


@pytest.fixture
def mailbox(monkeypatch):
    monkeypatch.setitem(auth.accounts, "valid-token", (ACCOUNT[0], encrypt(ACCOUNT[1])))
    with patch.object(common, "get_access_token") as get_token, \
         patch.object(create_drafts, "MailBox") as mailbox_class:
        get_token.return_value = SimpleNamespace(token="valid-token")
        box = mailbox_class.return_value.login.return_value.__enter__.return_value
        box.folder.list.return_value = FOLDERS
        yield SimpleNamespace(cls=mailbox_class, box=box, get_token=get_token)


def saved_message(mailbox):
    """Parse the raw message given to mailbox.append."""
    raw = mailbox.box.append.call_args.args[0]
    return email.message_from_bytes(raw)


def test_saves_the_draft_in_the_drafts_folder(mailbox):
    result = create_draft("bob@example.com", "Hello", "Hi Bob")
    assert mailbox.box.append.call_args.kwargs["folder"] == "Brouillons"
    assert result["status"] == "draft_saved"


def test_draft_content_and_flag(mailbox):
    create_draft("bob@example.com", "Hello", "Hi Bob")
    message = saved_message(mailbox)
    assert message["To"] == "bob@example.com"
    assert message["From"] == ACCOUNT[0]
    assert message["Subject"] == "Hello"
    assert "Hi Bob" in message.get_payload(decode=True).decode()
    assert "\\Draft" in mailbox.box.append.call_args.kwargs["flag_set"]


def test_draft_has_the_current_date(mailbox):
    """Without it, the confirmations show the draft as written on 01/01/1900."""
    create_draft("bob@example.com", "Hello", "Hi Bob")
    date = parsedate_to_datetime(saved_message(mailbox)["Date"])
    assert abs(datetime.now(UTC) - date) < timedelta(minutes=1)


def test_nothing_is_sent(mailbox):
    with patch("smtplib.SMTP") as smtp, patch("smtplib.SMTP_SSL") as smtp_ssl:
        create_draft("bob@example.com", "Hello", "Hi Bob")
    smtp.assert_not_called()
    smtp_ssl.assert_not_called()


def test_logs_in_with_the_token_owner_credentials(mailbox):
    create_draft("bob@example.com", "Hello", "Hi Bob")
    mailbox.cls.return_value.login.assert_called_once_with(*ACCOUNT)


def test_missing_drafts_folder_raises_a_clear_error(mailbox):
    mailbox.box.folder.list.return_value = [FOLDERS[0]]
    with pytest.raises(RuntimeError, match="Drafts folder"):
        create_draft("bob@example.com", "Hello", "Hi Bob")


@pytest.mark.parametrize(
    "bad_to", ["", "not-an-email", "a@b.com\nBcc: x@y.com", "a@b.com, c@d.com", "a@b.com\n"]
)
def test_invalid_recipient_is_rejected_before_any_connection(mailbox, bad_to):
    with pytest.raises(ValueError):
        create_draft(bad_to, "Hello", "Hi Bob")
    mailbox.cls.assert_not_called()


def test_newline_in_subject_is_rejected(mailbox):
    with pytest.raises(ValueError):
        create_draft("bob@example.com", "Hi\nBcc: x@y.com", "Body")
    mailbox.cls.assert_not_called()


def test_unknown_token_is_rejected(mailbox):
    mailbox.get_token.return_value = SimpleNamespace(token="unknown")
    with pytest.raises(PermissionError):
        create_draft("bob@example.com", "Hello", "Hi Bob")


def test_missing_token_is_rejected(mailbox):
    mailbox.get_token.return_value = None
    with pytest.raises(PermissionError):
        create_draft("bob@example.com", "Hello", "Hi Bob")


def test_draft_id_is_the_message_id(mailbox):
    result = create_draft("bob@example.com", "Hello", "Hi Bob")
    assert result["draft_id"] == saved_message(mailbox)["Message-ID"]


def test_folder_names_come_from_the_configuration(mailbox, monkeypatch):
    monkeypatch.setitem(common.FOLDER_NAMES, "\\Drafts", ("entw\u00fcrfe",))
    mailbox.box.folder.list.return_value = [
        FOLDERS[0], SimpleNamespace(name="Entw\u00fcrfe", delim="/", flags=())
    ]
    create_draft("bob@example.com", "Hello", "Hi Bob")
    assert mailbox.box.append.call_args.kwargs["folder"] == "Entw\u00fcrfe"

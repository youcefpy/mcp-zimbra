"""One email with an unusable charset or header must not block the mailbox."""
import time
from email.headerregistry import Address
from unittest.mock import patch

import pytest
from imap_tools import MailMessage

from mcp_zimbra.common import _question_delete_trash
from mcp_zimbra.tools import read_emails, search_emails, send_drafts

BAD = ["idna", "undefined", "punycode", "utf-8\0", "unknown-charset"]


def message(charset):
    word = f"=?{charset}?q?Hi=C3=A9?="
    raw = (
        f"From: {word} <a@example.com>\r\nTo: {word} <b@example.com>\r\n"
        f"Subject: {word}\r\nMIME-Version: 1.0\r\n"
        "Content-Type: multipart/mixed; boundary=B\r\n\r\n"
        f'--B\r\nContent-Type: text/plain; charset="{charset}"\r\n\r\nplain é\r\n'
        f'--B\r\nContent-Type: text/html; charset="{charset}"\r\n\r\n<p>html é</p>\r\n'
        f'--B\r\nContent-Type: application/pdf; name="{word}"\r\n\r\nx\r\n--B--\r\n'
    )
    return MailMessage([(b"1 (UID 5 FLAGS () RFC822.SIZE 500", raw.encode())])


@pytest.fixture
def inbox(monkeypatch):
    """An inbox with the given messages, for search_emails and read_email."""
    messages = []
    for module in (search_emails, read_emails):
        monkeypatch.setattr(module, "_get_credentials", lambda: ("me@example.com", "x"))
    with patch.object(search_emails, "MailBox") as mailbox:
        monkeypatch.setattr(read_emails, "MailBox", mailbox)
        opened = mailbox.return_value.login.return_value.__enter__.return_value
        opened.fetch.side_effect = lambda *args, **options: iter(messages)
        yield messages


@pytest.mark.parametrize("charset", BAD)
def test_search_still_lists_all_the_emails(inbox, charset):
    inbox += [message("utf-8"), message(charset), message("utf-8")]
    found = search_emails.search_emails()
    assert [email["sender"] for email in found] == ["a@example.com"] * 3
    assert "Hi" in found[1]["subject"]


@pytest.mark.parametrize("charset", BAD)
def test_the_email_can_be_read(inbox, charset):
    inbox.append(message(charset))
    email = read_emails.read_email("5")
    assert "plain é" in email["body"]
    assert email["to"] == ["b@example.com"]
    assert "html é" in inbox[0].html


@pytest.mark.parametrize("charset", BAD)
def test_the_confirmation_of_a_draft_can_be_shown(charset):
    sender = Address(addr_spec="me@example.com")
    assert "plain é" in send_drafts._question(message(charset), sender)


@pytest.mark.parametrize("charset", ["iso-8859-1", "windows-1252", "ISO-8859-15"])
def test_usual_charsets_are_still_respected(charset):
    raw = f"Content-Type: text/plain; charset={charset}\r\n\r\nété".encode(charset)
    assert MailMessage.from_bytes(raw).text == "été"


def test_a_slow_charset_does_not_freeze_the_server():
    raw = b"Content-Type: text/plain; charset=punycode\r\n\r\n-" + b"a9b" * 300_000
    start = time.monotonic()
    assert MailMessage.from_bytes(raw).text
    assert time.monotonic() - start < 2


INVALID_WORD = "=?utf-8?b?a?="  # this base64 cannot be decoded
NESTED_GROUPS = "a:" * 3000  # Python reads the groups of addresses recursively
HOSTILE_HEADERS = [
    ("Subject", INVALID_WORD),
    ("From", f"{INVALID_WORD} <a@example.com>"),
    ("To", f"{INVALID_WORD} <a@example.com>"),
    ("From", NESTED_GROUPS),
    ("To", NESTED_GROUPS),
]


def message_with(name, value):
    headers = {"From": "a@example.com", "To": "b@example.com", "Subject": "Hi"}
    headers[name] = value
    lines = "".join(f"{key}: {text}\r\n" for key, text in headers.items())
    raw = f"{lines}\r\nplain".encode()
    return MailMessage([(b"1 (UID 5 FLAGS () RFC822.SIZE 500", raw)])


@pytest.mark.parametrize("name, value", HOSTILE_HEADERS)
def test_a_hostile_header_does_not_block_the_tools(inbox, name, value):
    inbox += [message("utf-8"), message_with(name, value), message("utf-8")]
    assert len(search_emails.search_emails()) == 3
    assert "Move 3 message(s)" in _question_delete_trash("INBOX", inbox, False)

    inbox[:] = [message_with(name, value)]
    assert read_emails.read_email("5")["body"] == "plain"


def test_an_invalid_word_is_shown_as_it_is():
    assert message_with("Subject", INVALID_WORD).subject == INVALID_WORD


@pytest.mark.parametrize("name", ["From", "To", "Cc", "Reply-To"])
def test_the_address_after_an_invalid_name_is_still_read(name):
    email = message_with(name, f"{INVALID_WORD} <c@example.com>")
    values = {
        "From": (email.from_,), "To": email.to, "Cc": email.cc, "Reply-To": email.reply_to
    }
    assert values[name] == ("c@example.com",)


@pytest.mark.parametrize("name", ["Cc", "Bcc"])
def test_unreadable_recipients_are_not_seen_as_missing(name):
    """send_draft refuses the drafts with a Cc or a Bcc: it must still see them."""
    email = message_with(name, NESTED_GROUPS)
    assert email.cc or email.bcc


def test_a_null_character_in_the_charset_does_not_block_the_reading(inbox):
    raw = b"Content-Type: text/plain; charset*=x%00y''utf-8\r\n\r\nplain"
    inbox.append(MailMessage([(b"1 (UID 5 FLAGS () RFC822.SIZE 500", raw)]))
    assert read_emails.read_email("5")["body"] == "plain"

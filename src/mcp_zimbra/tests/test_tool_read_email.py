import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mcp_zimbra import common
from mcp_zimbra.crypto import encrypt
from mcp_zimbra.login import auth
from mcp_zimbra.tests.account import ACCOUNT
from mcp_zimbra.tools import read_emails


def make_message(uid="42", text="Hello Bob", html="", attachments=()):
    return SimpleNamespace(
        uid=uid,
        date=datetime(2026, 12, 19, 10, 0),
        from_="alice@example.com",
        to=("bob@example.com",),
        subject="Invoice",
        text=text,
        html=html,
        attachments=[SimpleNamespace(filename=name) for name in attachments],
    )


@pytest.fixture
def mailbox(monkeypatch):
    """Fake MailBox and a valid access token linked to ACCOUNT."""
    monkeypatch.setitem(auth.accounts, "valid-token", (ACCOUNT[0], encrypt(ACCOUNT[1])))
    with patch.object(common, "get_access_token") as get_token, \
         patch.object(read_emails, "MailBox") as mailbox_class:
        get_token.return_value = SimpleNamespace(token="valid-token")
        box = mailbox_class.return_value.login.return_value.__enter__.return_value
        box.fetch.return_value = [make_message()]
        yield SimpleNamespace(cls=mailbox_class, box=box, get_token=get_token)


def test_returns_the_full_message(mailbox):
    result = read_emails.read_email("42")
    assert result["uid"] == "42"
    assert result["sender"] == "alice@example.com"
    assert result["to"] == ["bob@example.com"]
    assert result["subject"] == "Invoice"
    assert result["date"] == "2026-12-19T10:00:00"
    assert result["body"] == "Hello Bob"
    assert result["truncated"] is False


def test_logs_in_with_the_token_owner_credentials(mailbox):
    read_emails.read_email("42")
    mailbox.cls.return_value.login.assert_called_once_with(*ACCOUNT)


def test_does_not_mark_the_message_as_read(mailbox):
    read_emails.read_email("42")
    kwargs = mailbox.box.fetch.call_args.kwargs
    assert kwargs["mark_seen"] is False
    assert kwargs["limit"] == 1


def test_unknown_uid_raises_a_clear_error(mailbox):
    mailbox.box.fetch.return_value = []
    with pytest.raises(ValueError, match="not found"):
        read_emails.read_email("999")


@pytest.mark.parametrize("bad_uid", ["abc", "1 OR 2", "", "-5", "1; DELETE"])
def test_invalid_uid_is_rejected_before_any_connection(mailbox, bad_uid):
    with pytest.raises(ValueError):
        read_emails.read_email(bad_uid)
    mailbox.cls.assert_not_called()


def test_long_body_is_truncated(mailbox):
    mailbox.box.fetch.return_value = [make_message(text="a" * 50_000)]
    result = read_emails.read_email("42")
    assert len(result["body"]) <= read_emails.MAX_BODY_CHARS
    assert result["truncated"] is True


def test_html_only_message_falls_back_to_plain_text(mailbox):
    mailbox.box.fetch.return_value = [
        make_message(text="", html="<p>Hello <b>Bob</b></p>")
    ]
    assert read_emails.read_email("42")["body"] == "Hello Bob"


def test_attachment_names_are_listed_but_not_downloaded(mailbox):
    mailbox.box.fetch.return_value = [make_message(attachments=("invoice.pdf",))]
    assert read_emails.read_email("42")["attachments"] == ["invoice.pdf"]


def test_unknown_token_is_rejected(mailbox):
    mailbox.get_token.return_value = SimpleNamespace(token="unknown")
    with pytest.raises(PermissionError):
        read_emails.read_email("42")


def test_missing_token_is_rejected(mailbox):
    mailbox.get_token.return_value = None
    with pytest.raises(PermissionError):
        read_emails.read_email("42")


@pytest.mark.parametrize(
    "html, text",
    [
        ("<style>p{color:red}</style><p>Hi</p><script>x()</script>", "Hi"),
        ("<SCRIPT type='a'>if (a < b) x()</SCRIPT >Hi", "Hi"),
        ("<p>Caf&eacute; &amp; th&#233;</p>", "Caf\u00e9 & th\u00e9"),
        ("Hi <!-- hidden --> Bob", "Hi  Bob"),
        ("2 < 3 & 4", "2 < 3 & 4"),
        ("Hi<script>never closed", "Hi"),
        ("<p>One</p><p>Two<br>Three</p>", "One\nTwo\nThree"),
        ("<table><tr><td>A</td><td>B</td></tr></table>", "A  B"),
        ("un<b>believ</b>able", "unbelievable"),
    ],
)
def test_html_to_text(html, text):
    assert read_emails._html_to_text(html) == text


@pytest.mark.parametrize("piece", ["<script>", "<style>x", "<", "<a b='", "<!--", "&#"])
def test_hostile_html_does_not_freeze_the_server(piece):
    start = time.perf_counter()
    read_emails._html_to_text(piece * 5_000)  # took hours with regular expressions
    assert time.perf_counter() - start < 5

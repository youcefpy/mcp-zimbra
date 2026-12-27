from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mcp_zimbra import common
from mcp_zimbra.crypto import encrypt
from mcp_zimbra.login import auth
from mcp_zimbra.tests.account import ACCOUNT
from mcp_zimbra.tools import search_emails


def make_message(uid="1", subject="Hello"):
    return SimpleNamespace(
        uid=uid,
        date=datetime(2026, 12, 19, 10, 0),
        from_="alice@example.com",
        subject=subject,
    )


@pytest.fixture
def mailbox(monkeypatch):
    """Fake MailBox and a valid access token linked to ACCOUNT."""
    monkeypatch.setitem(auth.accounts, "valid-token", (ACCOUNT[0], encrypt(ACCOUNT[1])))
    with patch.object(common, "get_access_token") as get_token, patch.object(search_emails, "MailBox") as mailbox_class:
        get_token.return_value = SimpleNamespace(token="valid-token")
        box = mailbox_class.return_value.login.return_value.__enter__.return_value
        box.fetch.return_value = [make_message("42", "Invoice")]
        yield SimpleNamespace(cls=mailbox_class, box=box, get_token=get_token)


def test_returns_message_summaries(mailbox):
    result = search_emails.search_emails(text="Bienvenue sur TopAchat")
    assert result == [
        {
            "uid": "42",
            "date": "2026-12-19T10:00:00",
            "sender": "alice@example.com",
            "subject": "Invoice",
        }
    ]


def test_logs_in_with_the_token_owner_credentials(mailbox):
    search_emails.search_emails()
    mailbox.cls.return_value.login.assert_called_once_with(*ACCOUNT)


def test_does_not_mark_messages_as_read(mailbox):
    search_emails.search_emails()
    kwargs = mailbox.box.fetch.call_args.kwargs
    assert kwargs["mark_seen"] is False
    assert kwargs["headers_only"] is True


def test_limit_is_capped_at_50(mailbox):
    search_emails.search_emails(limit=500)
    assert mailbox.box.fetch.call_args.kwargs["limit"] == 50


def test_unknown_token_is_rejected(mailbox):
    mailbox.get_token.return_value = SimpleNamespace(token="unknown")
    with pytest.raises(PermissionError):
        search_emails.search_emails()


def test_missing_token_is_rejected(mailbox):
    mailbox.get_token.return_value = None
    with pytest.raises(PermissionError):
        search_emails.search_emails()


@pytest.mark.parametrize("name", ["text", "sender"])
@pytest.mark.parametrize("character", ["\r\n", "\n", "\r", "\0"])
def test_a_filter_cannot_add_imap_commands(mailbox, name, character):
    with pytest.raises(ValueError, match="single line"):
        search_emails.search_emails(**{name: f"x{character}A1 DELETE Archive"})
    mailbox.cls.assert_not_called()


def test_filters_are_sent_to_the_server(mailbox):
    search_emails.search_emails(text="caf\u00e9", sender="a@b.com", since=date(2026, 12, 1))
    criteria = str(mailbox.box.fetch.call_args.args[0])
    assert 'TEXT "caf\u00e9"' in criteria
    assert 'FROM "a@b.com"' in criteria
    assert "SINCE 1-Dec-2026" in criteria

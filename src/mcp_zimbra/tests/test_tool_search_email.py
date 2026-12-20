from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mcp_zimbra import zimbra
from mcp_zimbra.login import auth

ACCOUNT = ("user@example.com", "secret")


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
    monkeypatch.setitem(auth.accounts, "valid-token", ACCOUNT)
    with patch.object(zimbra, "get_access_token") as get_token, patch.object(zimbra, "MailBox") as mailbox_class:
        get_token.return_value = SimpleNamespace(token="valid-token")
        box = mailbox_class.return_value.login.return_value.__enter__.return_value
        box.fetch.return_value = [make_message("42", "Invoice")]
        yield SimpleNamespace(cls=mailbox_class, box=box, get_token=get_token)


def test_returns_message_summaries(mailbox):
    result = zimbra.search_emails(text="Bienvenue sur TopAchat")
    assert result == [
        {
            "uid": "42",
            "date": "2026-12-19T10:00:00",
            "sender": "alice@example.com",
            "subject": "Invoice",
        }
    ]


def test_logs_in_with_the_token_owner_credentials(mailbox):
    zimbra.search_emails()
    mailbox.cls.return_value.login.assert_called_once_with(*ACCOUNT)


def test_does_not_mark_messages_as_read(mailbox):
    zimbra.search_emails()
    kwargs = mailbox.box.fetch.call_args.kwargs
    assert kwargs["mark_seen"] is False
    assert kwargs["headers_only"] is True


def test_limit_is_capped_at_50(mailbox):
    zimbra.search_emails(limit=500)
    assert mailbox.box.fetch.call_args.kwargs["limit"] == 50


def test_unknown_token_is_rejected(mailbox):
    mailbox.get_token.return_value = SimpleNamespace(token="unknown")
    with pytest.raises(PermissionError):
        zimbra.search_emails()


def test_missing_token_is_rejected(mailbox):
    mailbox.get_token.return_value = None
    with pytest.raises(PermissionError):
        zimbra.search_emails()
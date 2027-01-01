import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastmcp import Client

from mcp_zimbra import common, server
from mcp_zimbra.config import MAX_LIMIT
from mcp_zimbra.tools.list_trash import list_trash


def message(uid):
    return SimpleNamespace(
        uid=uid,
        subject=f"News {uid}",
        from_="ads@shop.com",
        to=("me@example.com",),
        date=datetime(2026, 12, 21, 10, 0),
    )


@pytest.fixture
def box(monkeypatch):
    mailbox_class = MagicMock()
    box = mailbox_class.return_value.login.return_value.__enter__.return_value
    box.folder.list.return_value = [
        SimpleNamespace(name="INBOX", delim="/", flags=()),
        SimpleNamespace(name="Corbeille", delim="/", flags=("\\Trash",)),
    ]
    box.uids.return_value = ["1", "2"]
    box.fetch.return_value = [message("2"), message("1")]
    monkeypatch.setattr(common, "MailBox", mailbox_class)
    monkeypatch.setattr(common, "get_access_token", lambda: SimpleNamespace(token="t"))
    monkeypatch.setattr(
        common.auth, "get_credentials", lambda token: ("me@example.com", "x")
    )
    return box


def test_returns_the_summaries_and_the_total(box):
    result = list_trash()
    assert result["folder"] == "Corbeille"
    assert result["total"] == 2
    assert [m["subject"] for m in result["messages"]] == ["News 2", "News 1"]
    # No uid: read_email would open another message, in the inbox
    assert result["messages"][0] == {
        "date": "2026-12-21T10:00:00",
        "sender": "ads@shop.com",
        "to": ["me@example.com"],
        "subject": "News 2",
    }


def test_only_reads_the_trash(box):
    list_trash()
    box.folder.set.assert_called_once_with("Corbeille")
    kwargs = box.fetch.call_args.kwargs
    assert kwargs["mark_seen"] is False
    assert kwargs["headers_only"] is True
    box.delete.assert_not_called()
    box.move.assert_not_called()


def test_empty_trash(box):
    box.uids.return_value = []
    assert list_trash() == {"folder": "Corbeille", "total": 0, "messages": []}
    box.fetch.assert_not_called()


@pytest.mark.parametrize(
    "limit, expected", [(3, 3), (0, 1), (-5, 1), (10_000, MAX_LIMIT)]
)
def test_only_the_newest_messages_are_downloaded(box, limit, expected):
    uids = [str(n) for n in range(1, MAX_LIMIT + 101)]
    box.uids.return_value = uids
    assert list_trash(limit=limit)["total"] == len(uids)
    assert str(box.fetch.call_args.args[0]) == f"(UID {','.join(uids[-expected:])})"


def test_missing_token_is_rejected(box, monkeypatch):
    monkeypatch.setattr(common, "get_access_token", lambda: None)
    with pytest.raises(PermissionError):
        list_trash()


def test_the_server_offers_it_as_read_only(box):
    async def main():
        async with Client(server.mcp) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            result = await client.call_tool("list_trash", {"limit": 2})
            return tools["list_trash"], result.data

    tool, data = asyncio.run(main())
    assert tool.annotations.model_dump(by_alias=True)["readOnlyHint"] is True
    assert data["total"] == 2

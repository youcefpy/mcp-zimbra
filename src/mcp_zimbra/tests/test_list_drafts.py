import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastmcp import Client

from mcp_zimbra import common, server
from mcp_zimbra.config import MAX_LIMIT, MAX_SHOWN
from mcp_zimbra.tools.list_drafts import list_drafts

UIDS = [str(n) for n in range(1, MAX_LIMIT + 101)]


def message(uid, to=("bob@example.com",)):
    return SimpleNamespace(
        uid=uid,
        subject=f"Draft {uid}",
        from_="me@example.com",
        to=to,
        date=datetime(2026, 12, 21, 10, 0),
    )


@pytest.fixture
def box(monkeypatch):
    mailbox_class = MagicMock()
    login = mailbox_class.return_value.login
    box = login.return_value.__enter__.return_value
    box.login = login
    box.folder.list.return_value = [
        SimpleNamespace(name="INBOX", delim="/", flags=()),
        SimpleNamespace(name="Corbeille", delim="/", flags=("\\Trash",)),
        SimpleNamespace(name="Brouillons", delim="/", flags=("\\Drafts",)),
    ]
    box.uids.return_value = ["1", "2"]
    box.fetch.return_value = [message("2"), message("1", to=())]
    monkeypatch.setattr(common, "MailBox", mailbox_class)
    monkeypatch.setattr(common, "get_access_token", lambda: SimpleNamespace(token="t"))
    monkeypatch.setattr(
        common.auth, "get_credentials", lambda token: ("me@example.com", "x")
    )
    return box


def downloaded(box):
    return str(box.fetch.call_args.args[0])


# _list_folder: the work on the mailbox


def test_helper_returns_the_folder_all_uids_and_the_messages(box):
    folder, uids, shown = common._list_folder("me@example.com", "x", "\\Drafts")
    assert (folder, uids) == ("Brouillons", ["1", "2"])
    assert [m.uid for m in shown] == ["2", "1"]
    box.login.assert_called_once_with("me@example.com", "x")


def test_helper_only_reads_the_drafts_folder(box):
    common._list_folder("me@example.com", "x", "\\Drafts")
    box.folder.set.assert_called_once_with("Brouillons")
    kwargs = box.fetch.call_args.kwargs
    assert kwargs["reverse"] is True  # the newest first
    assert kwargs["mark_seen"] is False
    assert kwargs["headers_only"] is True
    box.delete.assert_not_called()
    box.move.assert_not_called()


def test_helper_limits_the_download_by_default(box):
    box.uids.return_value = UIDS
    _, uids, _ = common._list_folder("me@example.com", "x", "\\Drafts")
    assert uids == UIDS
    assert downloaded(box) == f"(UID {','.join(UIDS[-MAX_SHOWN:])})"


def test_helper_fails_clearly_without_a_drafts_folder(box):
    box.folder.list.return_value = [SimpleNamespace(name="INBOX", delim="/", flags=())]
    with pytest.raises(RuntimeError, match="Drafts folder not found"):
        common._list_folder("me@example.com", "x", "\\Drafts")
    box.fetch.assert_not_called()


# list_drafts: the tool


def test_returns_the_summaries_and_the_total(box):
    draft = {
        "date": "2026-12-21T10:00:00",
        "sender": "me@example.com",
        "to": ["bob@example.com"],
        "subject": "Draft 2",
    }
    # No uid: read_email would open another message, in the inbox.
    # A draft may not have a recipient yet.
    assert list_drafts() == {
        "folder": "Brouillons",
        "total": 2,
        "messages": [draft, {**draft, "to": [], "subject": "Draft 1"}],
    }


def test_no_drafts(box):
    box.uids.return_value = []
    assert list_drafts() == {"folder": "Brouillons", "total": 0, "messages": []}
    box.fetch.assert_not_called()


@pytest.mark.parametrize(
    "limit, expected", [(3, 3), (0, 1), (-5, 1), (10_000, MAX_LIMIT)]
)
def test_only_the_newest_drafts_are_downloaded(box, limit, expected):
    box.uids.return_value = UIDS
    assert list_drafts(limit=limit)["total"] == len(UIDS)
    assert downloaded(box) == f"(UID {','.join(UIDS[-expected:])})"


def test_missing_token_is_rejected(box, monkeypatch):
    monkeypatch.setattr(common, "get_access_token", lambda: None)
    with pytest.raises(PermissionError):
        list_drafts()
    box.login.assert_not_called()


def test_the_server_offers_it_as_read_only(box):
    async def main():
        async with Client(server.mcp) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            result = await client.call_tool("list_drafts", {"limit": 2})
            return tools["list_drafts"], result.data

    tool, data = asyncio.run(main())
    assert tool.annotations.model_dump(by_alias=True)["readOnlyHint"] is True
    assert data["total"] == 2

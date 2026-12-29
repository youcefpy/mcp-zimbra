import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest
from fastmcp import Client, FastMCP
from fastmcp.client.elicitation import ElicitResult
from fastmcp.exceptions import ToolError

from mcp_zimbra import common
from mcp_zimbra.tools.delete_drafts import delete_drafts
from mcp_zimbra.tools.delete_emails import delete_emails
from mcp_zimbra.tools.delete_spams import delete_spams

MODES = ["legacy", "auto"]  # both protocol eras ask for confirmation differently


def message(uid, to="me@example.com", sender="ads@shop.com"):
    return SimpleNamespace(
        uid=uid,
        subject="Promo",
        from_=sender,
        to=(to,),
        date=datetime(2026, 12, 21, 10, 0),
    )


def folder(name, *flags):
    return SimpleNamespace(name=name, delim="/", flags=flags)


@pytest.fixture
def box(monkeypatch):
    mailbox_class = MagicMock()
    box = mailbox_class.return_value.login.return_value.__enter__.return_value
    box.client.capabilities = ("IMAP4REV1", "UIDPLUS")
    box.folder.list.return_value = [
        folder("INBOX"),
        folder("Trash", "\\Trash"),
        folder("Junk", "\\Junk"),
        folder("Drafts", "\\Drafts"),
    ]
    box.fetch.return_value = [message("1"), message("2")]
    monkeypatch.setattr(common, "MailBox", mailbox_class)
    monkeypatch.setattr(common, "get_access_token", lambda: SimpleNamespace(token="t"))
    monkeypatch.setattr(common.auth, "get_credentials", lambda token: ("me@example.com", "x"))
    return box


def run(tool, arguments, choice="Delete", mode="auto"):
    questions = []

    async def answer(question, response_type, params, context):
        questions.append(question)
        field = next(iter(params.requested_schema["properties"]))
        return ElicitResult(action="accept", content={field: choice})

    async def main():
        mcp = FastMCP("test")
        mcp.tool(tool)
        async with Client(mcp, elicitation_handler=answer, mode=mode) as client:
            return (await client.call_tool(tool.__name__, arguments)).data

    return asyncio.run(main()), questions


@pytest.mark.parametrize("mode", MODES)
def test_confirmed_emails_go_to_the_trash(box, mode):
    result, questions = run(delete_emails, {"on": "2026-12-21"}, mode=mode)
    assert result["status"] == "moved_to_trash"
    assert "Promo" in questions[0]
    box.move.assert_called_once_with(["1", "2"], "Trash", uid_expunge=True)


@pytest.mark.parametrize("mode", MODES)
def test_cancel_deletes_nothing(box, mode):
    result, _ = run(delete_emails, {"subject": "Promo"}, "Cancel", mode)
    assert result["status"] == "cancelled"
    box.move.assert_not_called()


def test_inbox_deletion_needs_a_filter(box):
    with pytest.raises(ToolError):
        run(delete_emails, {})
    box.move.assert_not_called()


def test_drafts_match_the_exact_recipient_only(box):
    box.fetch.return_value = [
        message("1", "toto@example.com"),
        message("2", "grototo@example.com"),
    ]
    run(delete_drafts, {"recipient": "toto@example.com"})
    result, questions = run(delete_drafts, {"recipient": "toto@example.com"})
    assert result["status"] == "moved_to_trash", result


def test_spams_are_taken_from_the_junk_folder(box):
    run(delete_spams, {})
    assert call("Junk") in box.folder.set.call_args_list
    box.move.assert_called_once_with(["1", "2"], "Trash", uid_expunge=True)


def test_spams_match_the_exact_sender_only(box):
    """The server also finds the addresses that contain the one of the filter."""
    box.fetch.return_value = [
        message("1", sender="Ads@Shop.com"),
        message("2", sender="not-ads@shop.com"),
        message("3", sender="ads@shop.com.example.org"),
    ]
    result, questions = run(delete_spams, {"sender": "ads@shop.com"})
    assert result["deleted"] == 1
    assert "Move 1 message(s)" in questions[0]
    box.move.assert_called_once_with(["1"], "Trash", uid_expunge=True)


def test_nothing_found_asks_nothing(box):
    box.fetch.return_value = []
    result, questions = run(delete_spams, {"text": "casino"})
    assert result["status"] == "nothing_found"
    assert questions == []


def test_a_changed_list_is_confirmed_again(box):
    box.fetch.side_effect = [[message("1")], [message("1"), message("2")]] + [
        [message("1"), message("2")]
    ] * 3
    _, questions = run(delete_spams, {})
    assert len(questions) == 2
    box.move.assert_called_once_with(["1", "2"], "Trash", uid_expunge=True)


@pytest.mark.parametrize(
    "tool, name",
    [
        (delete_emails, "subject"),
        (delete_drafts, "recipient"),
        (delete_drafts, "subject"),
        (delete_spams, "sender"),
        (delete_spams, "text"),
    ],
)
def test_a_filter_cannot_add_imap_commands(box, tool, name):
    with pytest.raises(ToolError, match="single line"):
        run(tool, {name: "x\r\nA1 DELETE Archive"})
    common.MailBox.assert_not_called()


def test_similar_addresses_do_not_use_up_the_limit(box):
    similar = [message(str(n), to="not-bob@example.com") for n in range(60)]
    messages = [*similar, message("99", to="bob@example.com")]
    # Like the real fetch(), apply the limit if there is one
    box.fetch.side_effect = lambda *a, **k: iter(messages[: k.get("limit")])
    result, _ = run(delete_drafts, {"recipient": "bob@example.com"})
    assert result["deleted"] == 1
    box.move.assert_called_once_with(["99"], "Trash", uid_expunge=True)


def test_more_than_a_batch_is_reported(box):
    box.fetch.return_value = [message(str(n)) for n in range(common.MAX_BATCH + 5)]
    result, _ = run(delete_drafts, {})
    assert result["deleted"] == common.MAX_BATCH
    assert result["more_remaining"] is True


def test_messages_deleted_by_another_app_are_not_removed(box):
    """Without MOVE and UIDPLUS, the server can only empty the whole folder."""
    box.client.capabilities = ("IMAP4REV1",)
    box.uids.return_value = ["1", "7"]  # 7 was marked by another mail app
    with pytest.raises(ToolError, match="Nothing was done"):
        run(delete_emails, {"on": "2026-12-21"})
    box.move.assert_not_called()

    box.uids.return_value = []
    run(delete_emails, {"on": "2026-12-21"})
    box.move.assert_called_once_with(["1", "2"], "Trash", uid_expunge=False)


def test_a_server_with_move_needs_no_check(box):
    box.client.capabilities = ("IMAP4REV1", "MOVE")
    run(delete_emails, {"on": "2026-12-21"})
    box.move.assert_called_once()
    box.uids.assert_not_called()

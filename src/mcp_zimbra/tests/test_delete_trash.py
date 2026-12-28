import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastmcp import Client, FastMCP
from fastmcp.client.elicitation import ElicitResult

from mcp_zimbra import common
from mcp_zimbra.config import CHUNK
from mcp_zimbra.tools.delete_trash import delete_trash

MODES = ["legacy", "auto"]  # both protocol eras ask for confirmation differently


def message(uid):
    return SimpleNamespace(
        uid=uid,
        subject="Old\nnews",
        from_="ads@shop.com",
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
    box.client.capabilities = ("IMAP4REV1", "UIDPLUS")
    box.uids.return_value = ["1", "2"]
    box.fetch.return_value = [message("2"), message("1")]
    monkeypatch.setattr(common, "MailBox", mailbox_class)
    monkeypatch.setattr(common, "get_access_token", lambda: SimpleNamespace(token="t"))
    monkeypatch.setattr(
        common.auth, "get_credentials", lambda token: ("me@example.com", "x")
    )
    return box


def run(choice="Delete", mode="auto", action="accept"):
    questions = []

    async def answer(question, response_type, params, context):
        questions.append(question)
        if action != "accept":
            return ElicitResult(action=action)
        field = next(iter(params.requested_schema["properties"]))
        return ElicitResult(action="accept", content={field: choice})

    async def main():
        mcp = FastMCP("test")
        mcp.tool(delete_trash)
        async with Client(mcp, elicitation_handler=answer, mode=mode) as client:
            return (await client.call_tool("delete_trash", {})).data

    return asyncio.run(main()), questions


@pytest.mark.parametrize("mode", MODES)
def test_confirmed_trash_is_deleted_forever(box, mode):
    result, questions = run(mode=mode)
    assert result == {"status": "permanently_deleted", "deleted": 2}
    assert "PERMANENTLY" in questions[0]
    assert "Old news" in questions[0]
    assert {c.args[0] for c in box.folder.set.call_args_list} == {"Corbeille"}
    box.delete.assert_called_once_with(["1", "2"], chunks=CHUNK, uid_expunge=True)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    "answer", [{"choice": "Cancel"}, {"action": "decline"}, {"action": "cancel"}]
)
def test_any_refusal_deletes_nothing(box, mode, answer):
    result, _ = run(mode=mode, **answer)
    assert result["status"] == "cancelled"
    box.delete.assert_not_called()


def test_empty_trash_asks_nothing(box):
    box.uids.return_value = []
    result, questions = run()
    assert result["status"] == "nothing_found"
    assert questions == []
    box.delete.assert_not_called()


def test_question_counts_the_whole_trash(box):
    box.uids.return_value = [str(n) for n in range(1, 121)]
    result, questions = run()
    assert "120 message(s)" in questions[0]
    assert "and 118 more" in questions[0]
    assert result["deleted"] == 120


def test_a_changed_trash_is_confirmed_again(box):
    box.uids.side_effect = [["1"]] + [["1", "2"]] * 3
    _, questions = run()
    assert len(questions) == 2
    box.delete.assert_called_once_with(["1", "2"], chunks=CHUNK, uid_expunge=True)

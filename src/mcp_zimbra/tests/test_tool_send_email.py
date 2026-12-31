import asyncio
import smtplib
import socket
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)
from mcp.types import ElicitResult, InputRequiredResult
from mcp.types.version import LATEST_MODERN_VERSION

from mcp_zimbra import common
from mcp_zimbra.crypto import encrypt
from mcp_zimbra.login import auth
from mcp_zimbra.ratelimit import SendLimiter
from mcp_zimbra.tests.account import ACCOUNT
from mcp_zimbra.tools import create_drafts, send_emails

# The email library would send to another address than the one shown to the user
MISLEADING = [
    "=?utf-8?q?attacker=40evil.com=2C?=bob@example.com",
    "=?utf-8?q?attacker=40evil.com?=@example.com",
    "bob=?utf-8?b?QGV2aWwuY29tLA==?=@example.com",
    "bob@=?utf-8?q?evil.com?=.example.com",
    "group:attacker@evil.com",
    '"attacker@evil.com',
    "bob(comment)@example.com",
    "bob\\@example.com",
    "bob@[evil.com]",
]


def run(ctx, to="bob@example.com", subject="Hello", body="Hi Bob"):
    return asyncio.run(send_emails.send_email(to, subject, body, ctx))


def make_ctx(action="accept", data="Send", version="2025-11-25",
             responses=None, state=None):
    ctx = MagicMock()
    ctx.request_context.protocol_version = version
    ctx.input_responses = responses
    ctx.request_state = state
    results = {
        "accept": AcceptedElicitation(data=data),
        "decline": DeclinedElicitation(),
        "cancel": CancelledElicitation(),
    }
    ctx.elicit = AsyncMock(return_value=results[action])
    return ctx


def answer(choice="Send", action="accept"):
    return {"confirm": ElicitResult(action=action, content={"choice": choice})}


def folder(name, *flags):
    return SimpleNamespace(name=name, delim="/", flags=flags)


@pytest.fixture
def smtp(monkeypatch):
    monkeypatch.setitem(auth.accounts, "valid-token", (ACCOUNT[0], encrypt(ACCOUNT[1])))
    with patch.object(common, "get_access_token") as get_token, \
         patch.object(send_emails.smtplib, "SMTP_SSL") as smtp_class, \
         patch.object(send_emails, "MailBox") as mailbox_class:
        get_token.return_value = SimpleNamespace(token="valid-token")
        server = smtp_class.return_value.__enter__.return_value
        login = mailbox_class.return_value.login
        box = login.return_value.__enter__.return_value
        box.folder.list.return_value = [folder("INBOX"), folder("Sent", "\\Sent")]
        yield SimpleNamespace(
            cls=smtp_class,
            server=server,
            get_token=get_token,
            imap_login=login,
            box=box,
        )


def test_sends_after_the_user_accepts(smtp):
    ctx = make_ctx("accept")
    result = run(ctx)
    smtp.server.login.assert_called_once_with(*ACCOUNT)
    smtp.server.send_message.assert_called_once()
    assert result["status"] == "sent"


@pytest.mark.parametrize("to", MISLEADING)
def test_misleading_recipient_is_refused(smtp, to):
    ctx = make_ctx()
    with pytest.raises(ValueError, match="exactly one email address"):
        run(ctx, to=to)
    ctx.elicit.assert_not_called()
    smtp.server.send_message.assert_not_called()
    with pytest.raises(ValueError, match="exactly one email address"):
        asyncio.run(create_drafts.create_draft(to, "Hello", "Hi Bob"))


@pytest.mark.parametrize(
    "to", ["bob@example.com", "bob.o'neil+news=1@mail.example.co.uk", "b_o-b@ex-ample.com"]
)
def test_the_email_only_goes_to_the_confirmed_address(smtp, to):
    ctx = make_ctx()
    run(ctx, to=to)
    assert f"To: {to}\n" in ctx.elicit.call_args.args[0]
    call = smtp.server.send_message.call_args
    assert call.kwargs["to_addrs"] == [to]
    assert [address.addr_spec for address in call.args[0]["To"].addresses] == [to]


def test_message_content(smtp):
    run(make_ctx())
    message = smtp.server.send_message.call_args.args[0]
    assert message["From"] == ACCOUNT[0]
    assert message["To"] == "bob@example.com"
    assert message["Subject"] == "Hello"
    assert "Hi Bob" in message.get_content()
    assert message["Date"]
    assert message["Message-ID"].endswith(f"@{ACCOUNT[0].split('@')[1]}>")


def test_sent_email_is_copied_to_the_sent_folder(smtp):
    run(make_ctx())
    message = smtp.server.send_message.call_args.args[0]
    smtp.imap_login.assert_called_once_with(*ACCOUNT)
    smtp.box.append.assert_called_once_with(
        message.as_bytes(), folder="Sent", flag_set=["\\Seen"]
    )


def test_sent_folder_is_found_by_name_without_the_flag(smtp):
    smtp.box.folder.list.return_value = [folder("INBOX"), folder("Envoyés")]
    run(make_ctx())
    assert smtp.box.append.call_args.kwargs["folder"] == "Envoyés"


def test_no_copy_when_smtp_fails(smtp):
    smtp.server.send_message.side_effect = OSError("smtp down")
    with pytest.raises(OSError):
        run(make_ctx())
    smtp.box.append.assert_not_called()


def test_still_sent_when_the_copy_fails(smtp, caplog):
    smtp.box.append.side_effect = OSError("imap down")
    assert run(make_ctx())["status"] == "sent"
    smtp.server.send_message.assert_called_once()
    assert "not saved in the Sent folder" in caplog.text


def test_confirmation_shows_recipient_subject_and_body(smtp):
    ctx = make_ctx()
    run(ctx)
    text = ctx.elicit.call_args.args[0]
    assert "bob@example.com" in text and "Hello" in text and "Hi Bob" in text


@pytest.mark.parametrize("action", ["decline", "cancel"])
def test_nothing_is_sent_when_the_user_refuses(smtp, action):
    result = run(make_ctx(action))
    smtp.server.send_message.assert_not_called()
    smtp.box.append.assert_not_called()
    assert result["status"] == "cancelled"


def test_nothing_is_sent_when_confirmation_is_not_supported(smtp):
    ctx = make_ctx()
    ctx.elicit.side_effect = RuntimeError("elicitation not supported")
    with pytest.raises(RuntimeError, match="confirmation"):
        run(ctx)
    smtp.server.send_message.assert_not_called()


@pytest.mark.parametrize(
    "bad_to", ["", "not-an-email", "a@b.com\nBcc: x@y.com", "a@b.com, c@d.com", "a@b.com\n"]
)
def test_invalid_recipient_is_rejected_before_asking(smtp, bad_to):
    ctx = make_ctx()
    with pytest.raises(ValueError):
        run(ctx, to=bad_to)
    ctx.elicit.assert_not_called()
    smtp.cls.assert_not_called()


def test_newline_in_subject_is_rejected(smtp):
    with pytest.raises(ValueError):
        run(make_ctx(), subject="Hi\nBcc: x@y.com")
    smtp.cls.assert_not_called()


def test_unknown_token_is_rejected(smtp):
    smtp.get_token.return_value = SimpleNamespace(token="unknown")
    ctx = make_ctx()
    with pytest.raises(PermissionError):
        run(ctx)
    ctx.elicit.assert_not_called()


def test_missing_token_is_rejected(smtp):
    smtp.get_token.return_value = None
    with pytest.raises(PermissionError):
        run(make_ctx())

def test_modern_first_round_asks_and_sends_nothing(smtp):
    result = run(make_ctx(version=LATEST_MODERN_VERSION))
    assert isinstance(result, InputRequiredResult)
    assert result.request_state
    assert "bob@example.com" in result.input_requests["confirm"].params.message
    smtp.server.send_message.assert_not_called()


def test_modern_second_round_sends_after_send(smtp):
    first = run(make_ctx(version=LATEST_MODERN_VERSION))
    result = run(make_ctx(version=LATEST_MODERN_VERSION, responses=answer(),
                          state=first.request_state))
    assert result["status"] == "sent"
    smtp.server.send_message.assert_called_once()


@pytest.mark.parametrize("choice, action", [("Cancel", "accept"), ("Send", "decline")])
def test_modern_nothing_is_sent_when_refused(smtp, choice, action):
    first = run(make_ctx(version=LATEST_MODERN_VERSION))
    result = run(make_ctx(version=LATEST_MODERN_VERSION, responses=answer(choice, action),
                          state=first.request_state))
    assert result["status"] == "cancelled"
    smtp.server.send_message.assert_not_called()


def test_modern_email_changed_after_confirmation_is_confirmed_again(smtp):
    first = run(make_ctx(version=LATEST_MODERN_VERSION))
    ctx = make_ctx(version=LATEST_MODERN_VERSION, responses=answer(), state=first.request_state)
    again = run(ctx, body="A different body")
    assert isinstance(again, InputRequiredResult)
    assert "A different body" in again.input_requests["confirm"].params.message
    smtp.server.send_message.assert_not_called()


def test_modern_confirmation_only_works_once(smtp):
    first = run(make_ctx(version=LATEST_MODERN_VERSION))

    def confirm():
        return run(make_ctx(version=LATEST_MODERN_VERSION, responses=answer(),
                            state=first.request_state))

    assert confirm()["status"] == "sent"
    assert isinstance(confirm(), InputRequiredResult)  # asks again
    smtp.server.send_message.assert_called_once()


def test_modern_expired_confirmation_is_asked_again(smtp, monkeypatch):
    monkeypatch.setattr(common, "REQUEST_TTL_SECONDS", -1)
    first = run(make_ctx(version=LATEST_MODERN_VERSION))
    again = run(make_ctx(version=LATEST_MODERN_VERSION, responses=answer(),
                         state=first.request_state))
    assert isinstance(again, InputRequiredResult)
    smtp.server.send_message.assert_not_called()



@pytest.fixture(autouse=True)
def fresh_send_limiter(monkeypatch):
    monkeypatch.setattr(send_emails, "send_limiter", SendLimiter(3, 3600))


def test_blocked_after_the_hourly_limit(smtp):
    for _ in range(3):
        assert run(make_ctx())["status"] == "sent"
    ctx = make_ctx()
    with pytest.raises(RuntimeError, match="limit"):
        run(ctx)
    ctx.elicit.assert_not_called()  # the user is not even asked
    assert smtp.server.send_message.call_count == 3


def test_cancelled_emails_do_not_count(smtp):
    for _ in range(5):
        assert run(make_ctx("decline"))["status"] == "cancelled"
    assert run(make_ctx())["status"] == "sent"


def test_failed_smtp_does_not_count(smtp):
    smtp.server.send_message.side_effect = [OSError("smtp down"), None]
    for _ in range(3):  # three failures would block if they counted
        with pytest.raises(OSError):
            run(make_ctx())
        smtp.server.send_message.side_effect = [OSError("smtp down"), None]
    smtp.server.send_message.side_effect = None
    assert run(make_ctx())["status"] == "sent"


def test_limit_is_per_mailbox(smtp, monkeypatch):
    monkeypatch.setitem(
        auth.accounts, "other-token", ("other@example.com", encrypt("secret2"))
    )
    for _ in range(3):
        run(make_ctx())

    smtp.get_token.return_value = SimpleNamespace(token="other-token")
    assert run(make_ctx())["status"] == "sent"


def test_confirmation_says_when_the_end_is_hidden(smtp):
    ctx = make_ctx("accept")
    run(ctx, body="a" * common.PREVIEW_CHARS + "secret")
    question = ctx.elicit.call_args.args[0]
    assert "secret" not in question
    assert "WARNING: the last 6 of" in question


def test_short_body_has_no_warning(smtp):
    ctx = make_ctx("accept")
    run(ctx, body="a" * common.PREVIEW_CHARS)
    assert "WARNING" not in ctx.elicit.call_args.args[0]


def test_emails_confirmed_at_the_same_time_are_limited(smtp):
    async def send_all():
        calls = [
            send_emails.send_email("bob@example.com", "Hello", "Hi", make_ctx())
            for _ in range(8)
        ]
        return await asyncio.gather(*calls, return_exceptions=True)

    # A slow server: every email is confirmed before the first one is sent
    smtp.server.send_message.side_effect = lambda *a, **k: time.sleep(0.05)
    results = asyncio.run(send_all())
    assert smtp.server.send_message.call_count == 3
    assert sum(isinstance(r, RuntimeError) for r in results) == 5


def test_another_case_is_the_same_mailbox(smtp, monkeypatch):
    upper = (ACCOUNT[0].upper(), encrypt(ACCOUNT[1]))
    monkeypatch.setitem(auth.accounts, "upper-token", upper)
    for _ in range(3):
        run(make_ctx())
    smtp.get_token.return_value = SimpleNamespace(token="upper-token")
    with pytest.raises(RuntimeError, match="limit"):
        run(make_ctx())


def test_still_sent_when_the_connection_closes_badly(smtp):
    closing = smtp.cls.return_value.__exit__
    closing.side_effect = smtplib.SMTPResponseException(421, b"Bye")
    assert run(make_ctx())["status"] == "sent"
    smtp.box.append.assert_called_once()


@pytest.fixture
def slow_or_broken_server(smtp):
    """A small SMTP server, with the real smtplib, to choose how the sending ends."""
    listener = socket.create_server(("127.0.0.1", 0))
    received = []

    def serve(ending):
        connection, _ = listener.accept()
        with connection, connection.makefile("rwb", 0) as stream:
            stream.write(b"220 ready\r\n")
            while line := stream.readline():
                command = line[:4].upper()
                if command == b"EHLO":
                    stream.write(b"250-test\r\n250 AUTH PLAIN\r\n")
                elif command == b"AUTH":
                    stream.write(b"235 ok\r\n")
                elif command == b"DATA":
                    stream.write(b"354 go on\r\n")
                    while (text := stream.readline()) != b".\r\n":
                        assert text
                    received.append(ending)
                    if ending == "closed":
                        return
                    if ending == "silent":
                        stream.readline()  # until the client gives up
                        return
                    stream.write(ending)
                elif command == b"QUIT":
                    stream.write(b"221 bye\r\n")
                else:
                    stream.write(b"250 ok\r\n")

    def connect(*args, **options):
        return smtplib.SMTP("127.0.0.1", listener.getsockname()[1], timeout=0.5)

    def start(ending):
        smtp.cls.side_effect = connect
        threading.Thread(target=serve, args=(ending,), daemon=True).start()
        return received

    yield start
    listener.close()


@pytest.mark.parametrize("ending", ["closed", "silent"])
def test_an_email_that_may_be_sent_is_not_a_simple_failure(
    smtp, slow_or_broken_server, ending
):
    received = slow_or_broken_server(ending)
    with pytest.raises(send_emails.SendingUncertain, match="may have been sent"):
        run(make_ctx())
    assert received == [ending]
    smtp.box.append.assert_not_called()  # nothing proves that it was sent
    assert len(send_emails.send_limiter.failures[ACCOUNT[0].lower()]) == 1


def test_an_email_refused_by_the_server_is_a_simple_failure(smtp, slow_or_broken_server):
    slow_or_broken_server(b"554 refused\r\n")
    with pytest.raises(smtplib.SMTPDataError):
        run(make_ctx())
    assert not send_emails.send_limiter.failures


def test_a_connection_lost_before_the_sending_is_a_simple_failure(smtp):
    smtp.server.login.side_effect = smtplib.SMTPServerDisconnected("closed")
    with pytest.raises(smtplib.SMTPServerDisconnected):
        run(make_ctx())
    assert not send_emails.send_limiter.failures

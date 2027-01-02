import asyncio
import email
import re
import smtplib
from email.headerregistry import Address
from email.message import EmailMessage
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp.server.elicitation import AcceptedElicitation
from imap_tools import MailMessage
from mcp.types import ElicitResult, InputRequiredResult
from mcp.types.version import LATEST_MODERN_VERSION

from mcp_zimbra import common
from mcp_zimbra.ratelimit import SendLimiter
from mcp_zimbra.tools import send_drafts, send_emails

ME = "me@example.com"
FOLDERS = [
    SimpleNamespace(name="Brouillons", delim="/", flags=("\\Drafts",)),
    SimpleNamespace(name="Envoyés", delim="/", flags=("\\Sent",)),
    SimpleNamespace(name="Corbeille", delim="/", flags=("\\Trash",)),
]


class Mailbox:
    """Fake IMAP mailbox that applies the search criteria to its drafts."""

    def __init__(self):
        self.drafts = {}
        self.sent, self.trash = [], []
        self.folder = SimpleNamespace(list=lambda: FOLDERS, set=lambda name: None)
        self.client = SimpleNamespace(capabilities=("IMAP4REV1", "UIDPLUS"))
        self.move_error = None

    def login(self, *credentials):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return None

    def add(self, uid, to="bob@example.com", subject="Hello", body="Hi Bob",
            draft_id="<1@example.com>", file=None, sender=ME, **headers):
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, to, subject
        if draft_id:
            message["Message-ID"] = draft_id
        for name, value in headers.items():
            message[name.replace("_", "-")] = value
        message.set_content(body)
        if file:
            message.add_attachment(
                file, maintype="application", subtype="pdf", filename="cv.pdf"
            )
        self.drafts[uid] = message.as_bytes()

    def fetch(self, criteria, **options):
        text = str(criteria)
        for uid, raw in list(self.drafts.items()):
            message = MailMessage([(f"1 (UID {uid} FLAGS ())".encode(), raw)])
            wanted = {
                "UID ": uid,
                'HEADER "Message-ID" ': message.obj["Message-ID"] or "",
                "SUBJECT ": message.subject,
                "TO ": ",".join(message.to),
            }
            found = [
                re.search(re.escape(key) + r'"?([^")]+)', text) for key in wanted
            ]
            if all(m is None or m[1] in v for m, v in zip(found, wanted.values())):
                yield message

    def append(self, raw, folder, flag_set):
        self.sent.append((folder, raw))

    def move(self, uids, folder, uid_expunge):
        if self.move_error:
            raise self.move_error
        self.trash += [(folder, uid) for uid in uids]
        for uid in uids:
            del self.drafts[uid]


@pytest.fixture
def box(monkeypatch):
    monkeypatch.setattr(common, "get_access_token", lambda: SimpleNamespace(token="t"))
    monkeypatch.setattr(common.auth, "get_credentials", lambda token: (ME, "x"))
    monkeypatch.setattr(send_emails, "send_limiter", SendLimiter(3, 3600))
    mailbox = Mailbox()
    for module in (common, send_drafts, send_emails):
        monkeypatch.setattr(module, "MailBox", lambda *args, **options: mailbox)
    with patch.object(send_emails.smtplib, "SMTP_SSL") as smtp:
        mailbox.smtp = smtp.return_value.__enter__.return_value
        yield mailbox


def make_ctx(choice="Send", version="2025-11-25", responses=None, state=None):
    ctx = MagicMock(input_responses=responses, request_state=state)
    ctx.request_context.protocol_version = version
    ctx.elicit = AsyncMock(return_value=AcceptedElicitation(data=choice))
    return ctx


def run(ctx=None, **values):
    return asyncio.run(send_drafts.send_draft(ctx or make_ctx(), **values))


def test_draft_goes_from_drafts_to_sent(box):
    box.add("7")
    box.add("8", draft_id="<2@example.com>")
    result = run(draft_id="<1@example.com>")
    assert result["status"] == "sent" and result["draft_removed"]
    message = box.smtp.send_message.call_args.args[0]
    assert message["To"] == "bob@example.com"
    assert message["From"] == ME
    assert message["Date"]
    assert "Hi Bob" in message.get_content()
    assert [folder for folder, _ in box.sent] == ["Envoyés"]
    assert box.trash == [("Corbeille", "7")]  # the other draft is not touched
    assert list(box.drafts) == ["8"]


def test_reply_stays_in_its_conversation(box):
    """Outlook uses ids that are longer than a line of 78 characters."""
    first = f"<{'A' * 60}@first.prod.outlook.com>"
    last = f"<{'B' * 60}@last.prod.outlook.com>"
    box.add("7")
    headers = f"In-Reply-To: {last}\r\nReferences: {first}\r\n {last}\r\n"
    box.drafts["7"] = headers.encode() + box.drafts["7"]
    run(draft_id="<1@example.com>")

    message = box.smtp.send_message.call_args.args[0]
    with smtplib.SMTP() as smtp, patch.object(smtp, "sendmail") as sendmail, \
         patch.object(smtp, "ehlo_or_helo_if_needed"):
        smtp.send_message(message)  # the real one writes the headers again
    [(_, copy)] = box.sent
    for raw in (sendmail.call_args.args[2], copy):
        sent = email.message_from_bytes(raw)
        assert sent["In-Reply-To"].strip() == last
        assert sent["References"].split() == [first, last]


def test_draft_only_goes_to_the_confirmed_address(box):
    box.add("7")
    run(draft_id="<1@example.com>")
    assert box.smtp.send_message.call_args.kwargs["to_addrs"] == ["bob@example.com"]


def test_draft_with_a_misleading_recipient_is_refused(box):
    box.add("7")
    encoded = b"To: =?utf-8?q?attacker=40evil.com=2C?=bob@example.com"
    box.drafts["7"] = box.drafts["7"].replace(b"To: bob@example.com", encoded)
    assert encoded in box.drafts["7"]
    with pytest.raises(ValueError, match="exactly one recipient"):
        run(draft_id="<1@example.com>")
    box.smtp.send_message.assert_not_called()


def test_draft_edited_in_the_webmail_is_found_and_sent_as_it_is_now(box):
    box.add("9", body="New text", draft_id="<new@webmail>")
    ctx = make_ctx()
    run(ctx, draft_id="<1@example.com>", to="bob@example.com", subject="Hello")
    assert "New text" in ctx.elicit.call_args.args[0]
    message = box.smtp.send_message.call_args.args[0]
    assert "New text" in message.get_body().get_content()


def refused_for_its_attachments(box):
    ctx = make_ctx()
    with pytest.raises(ValueError, match="attachments or images are not supported"):
        run(ctx, draft_id="<1@example.com>")
    ctx.elicit.assert_not_called()
    box.smtp.send_message.assert_not_called()
    assert list(box.drafts) == ["7"]  # the draft stays where it is


def test_draft_with_an_attachment_is_refused(box):
    box.add("7", file=b"%PDF")
    refused_for_its_attachments(box)


def draft_with_part(headers):
    return (
        "From: me@example.com\r\nTo: bob@example.com\r\nSubject: Hello\r\n"
        "Message-ID: <1@example.com>\r\nMIME-Version: 1.0\r\n"
        "Content-Type: multipart/mixed; boundary=B\r\n\r\n"
        "--B\r\nContent-Type: text/plain\r\n\r\nHi Bob\r\n"
        f"--B\r\n{headers}\r\n\r\nhidden\r\n--B--\r\n"
    ).encode()


@pytest.mark.parametrize("headers", [
    "Content-Type: application/octet-stream",
    "Content-Type: text/calendar",
    "Content-Type: text/csv",
    "Content-Type: message/rfc822\r\n\r\nSubject: forwarded",
    "Content-Type: image/png\r\nContent-ID: <logo>",
    "Content-Type: text/plain; name=notes.txt",
    "Content-Type: text/plain\r\nContent-Disposition: attachment",
])
def test_draft_with_a_part_that_is_not_shown_is_refused(box, headers):
    box.drafts["7"] = draft_with_part(headers)
    refused_for_its_attachments(box)


def test_draft_with_a_text_and_an_html_version_is_sent(box):
    box.drafts["7"] = draft_with_part("Content-Type: text/html")
    assert run(draft_id="<1@example.com>")["status"] == "sent"


def test_several_matches_send_nothing(box):
    box.add("7")
    box.add("8", draft_id="<2@example.com>")
    ctx = make_ctx()
    with pytest.raises(ValueError, match="Several drafts") as error:
        run(ctx, to="bob@example.com", subject="Hello")
    assert "<2@example.com>" in str(error.value)
    ctx.elicit.assert_not_called()


@pytest.mark.parametrize("values", [
    {}, {"draft_id": "<unknown@x>"}, {"subject": "Hello\r\nx"},
])
def test_bad_or_unknown_draft_is_refused(box, values):
    box.add("7")
    with pytest.raises(ValueError):
        run(**values)
    box.smtp.send_message.assert_not_called()


@pytest.mark.parametrize("extra", [
    {"to": "bob@example.com, eve@example.com"},
    {"Cc": "eve@example.com"},
    {"Bcc": "eve@example.com"},
    {"to": ""},
])
def test_only_one_recipient_is_allowed(box, extra):
    box.add("7", **extra)
    with pytest.raises(ValueError, match="one recipient"):
        run(draft_id="<1@example.com>")
    box.smtp.send_message.assert_not_called()


def test_resent_headers_cannot_change_the_recipient(box):
    box.add("7", Resent_To="eve@example.com", Resent_Date="Mon, 1 Jan 2024 10:00:00 +0000")
    run(draft_id="<1@example.com>")
    message = box.smtp.send_message.call_args.args[0]
    assert not [name for name in message if name.lower().startswith("resent")]


def test_draft_deleted_after_the_search_is_not_sent(box, monkeypatch):
    box.add("7")
    fetch = box.fetch

    def fetch_after_deletion(criteria, **options):
        if "UID" in str(criteria):  # the search is done: now the draft is read
            box.drafts.clear()
        return fetch(criteria, **options)

    monkeypatch.setattr(box, "fetch", fetch_after_deletion)
    ctx = make_ctx()
    with pytest.raises(ValueError, match="nothing was sent"):
        run(ctx, draft_id="<1@example.com>")
    ctx.elicit.assert_not_called()
    box.smtp.send_message.assert_not_called()


@pytest.mark.parametrize("header", [b"", b"Message-ID: \r\n"])
def test_draft_without_an_id_gets_one(box, header):
    box.add("7", draft_id=None)
    box.drafts["7"] = header + box.drafts["7"]
    run(to="bob@example.com", subject="Hello")
    message = box.smtp.send_message.call_args.args[0]
    assert len(message.get_all("Message-ID")) == 1
    assert re.fullmatch(r"<[^<>@\s]+@example\.com>", message["Message-ID"])


def test_draft_is_kept_when_the_user_refuses(box):
    box.add("7")
    assert run(make_ctx("Cancel"), draft_id="<1@example.com>")["status"] == "cancelled"
    box.smtp.send_message.assert_not_called()
    assert list(box.drafts) == ["7"]


def test_draft_is_kept_when_sending_fails(box):
    box.add("7")
    box.smtp.send_message.side_effect = OSError("smtp down")
    with pytest.raises(OSError):
        run(draft_id="<1@example.com>")
    assert list(box.drafts) == ["7"]


def test_draft_is_kept_when_it_may_be_sent(box):
    box.add("7")
    box.smtp.send_message.side_effect = smtplib.SMTPServerDisconnected("closed")
    with pytest.raises(send_emails.SendingUncertain, match="may have been sent"):
        run(draft_id="<1@example.com>")
    assert list(box.drafts) == ["7"]


def test_still_sent_when_the_draft_cannot_be_removed(box):
    box.add("7")
    box.move_error = OSError("imap down")
    result = run(draft_id="<1@example.com>")
    assert result["status"] == "sent" and not result["draft_removed"]


def test_hourly_limit_is_shared_with_send_email(box):
    box.add("7")
    for _ in range(3):
        send_emails.send_limiter.record_send(ME)
    with pytest.raises(RuntimeError, match="limit"):
        run(draft_id="<1@example.com>")


@pytest.mark.parametrize("edited", [False, True])
def test_modern_flow_sends_only_what_was_confirmed(box, edited):
    box.add("7")
    first = run(make_ctx(version=LATEST_MODERN_VERSION), draft_id="<1@example.com>")
    assert isinstance(first, InputRequiredResult)
    box.smtp.send_message.assert_not_called()
    if edited:
        box.add("7", body="Another text")
    responses = {"confirm": ElicitResult(action="accept", content={"choice": "Send"})}
    ctx = make_ctx(version=LATEST_MODERN_VERSION, responses=responses, state=first.request_state)
    if edited:
        again = run(ctx, draft_id="<1@example.com>")
        assert isinstance(again, InputRequiredResult)  # asked again, with the new text
        assert "Another text" in again.input_requests["confirm"].params.message
        box.smtp.send_message.assert_not_called()
    else:
        assert run(ctx, draft_id="<1@example.com>")["status"] == "sent"


@pytest.mark.parametrize(
    "html, warned",
    [("<p>Hi <b>Bob</b></p>", False),
     ("<p>Hi Bob</p><p style='display:none'>Other text</p>", True), ("<p>Other text</p>", True), ("<img src=x>", True)],
)
def test_different_html_version_is_shown(html, warned):
    draft = SimpleNamespace(
        text="Hi Bob\n", html=html, subject="Hello", to=("bob@example.com",), attachments=[],
        obj=EmailMessage(), reply_to=(),
    )
    question = send_drafts._question(draft, Address(addr_spec=ME))
    assert "Hi Bob" in question
    assert ("WARNING" in question) is warned
    assert ("Other text" in question) is ("Other" in html)


def test_link_address_is_shown_before_sending():
    draft = SimpleNamespace(
        text="See www.bank.example\n",
        html='<p>See <a href="https://evil.example">www.bank.example</a></p>',
        subject="Hello", to=("bob@example.com",), attachments=[],
        obj=EmailMessage(), reply_to=(),
    )
    question = send_drafts._question(draft, Address(addr_spec=ME))
    assert "WARNING" in question
    assert "www.bank.example [https://evil.example]" in question


@pytest.mark.parametrize("chosen, name, address", [
    ("Zo\u00e9 Martin <alias@example.com>", "Zo\u00e9 Martin", "alias@example.com"),
    ('"Martin, Bob" <me@example.com>', "Martin, Bob", ME),
    ("undisclosed", "", ME),
    ("", "", ME),
])
def test_the_sender_chosen_in_the_webmail_is_kept(box, chosen, name, address):
    box.add("7", sender=chosen)
    ctx = make_ctx()
    run(ctx, draft_id="<1@example.com>")
    call = box.smtp.send_message.call_args
    (sender,) = call.args[0]["From"].addresses
    assert (sender.display_name, sender.addr_spec) == (name, address)
    assert call.kwargs["from_addr"] == ME  # the account that signed in
    question = ctx.elicit.call_args.args[0]
    assert f"From: {sender}\n" in question
    # What is saved in the Sent folder can be read again
    assert MailMessage.from_bytes(box.sent[0][1]).from_ == address


@pytest.mark.parametrize("reply_to, shown", [
    ("Other <other@example.org>", "\nReplies go to: other@example.org\n"),
    ("not an address", "\nReplies go to: "),
    ("Me@example.com", None),  # the sender, as usual
])
def test_another_reply_address_is_shown(box, reply_to, shown):
    box.add("7", Reply_To=reply_to)
    ctx = make_ctx()
    run(ctx, draft_id="<1@example.com>")
    question = ctx.elicit.call_args.args[0]
    if shown:
        assert shown in question
    else:
        assert "Replies go to" not in question

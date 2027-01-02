import time
from datetime import datetime
from email.message import EmailMessage
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mcp_zimbra import common
from mcp_zimbra.crypto import encrypt
from mcp_zimbra.login import auth
from mcp_zimbra.tests.account import ACCOUNT
from mcp_zimbra.tools import read_emails


def make_message(uid="42", text="Hello Bob", html="", attachments=(), size=1000):
    return SimpleNamespace(
        uid=uid,
        date=datetime(2026, 12, 19, 10, 0),
        from_="alice@example.com",
        to=("bob@example.com",),
        subject="Invoice",
        text=text,
        html=html,
        attachments=[SimpleNamespace(filename=name) for name in attachments],
        size_rfc822=size,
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


def test_long_body_is_truncated(mailbox, monkeypatch):
    monkeypatch.setattr(read_emails, "MAX_BODY_CHARS", 100)
    mailbox.box.fetch.return_value = [make_message(text="a" * 101)]
    result = read_emails.read_email("42")
    assert result["body"] == "a" * 100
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


@pytest.mark.parametrize("style", ["/*" * 200_000, "opacity:" + "0" * 400_000 + "x"])
def test_hostile_style_does_not_freeze_the_server(style):
    start = time.perf_counter()
    assert read_emails._html_to_text(f"<p style='{style}'>Hi</p>") == "Hi"
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize("piece", ["<script>", "<style>x", "<", "<a b='", "<!--", "&#"])
def test_hostile_html_does_not_freeze_the_server(piece):
    start = time.perf_counter()
    read_emails._html_to_text(piece * 5_000)  # took hours with regular expressions
    assert time.perf_counter() - start < 5


HIDDEN = "<div style='display:none'>secret</div>"


@pytest.mark.parametrize("html, text", [
    (f"Hi {HIDDEN}Bob", "Hi\nBob"),
    ("<div style='DISPLAY : None !important'>secret</div>Bob", "Bob"),
    ("<div style='color:red;display:/*x*/none'>secret</div>Bob", "Bob"),
    ("<span style='visibility:hidden'>secret</span>Bob", "Bob"),
    ("<span style='opacity:0.0'>secret</span>Bob", "Bob"),
    ("<div style='max-height:0px;overflow:hidden'>secret</div>Bob", "Bob"),
    ("<div hidden>secret</div>Bob", "Bob"),
    ("<div hidden><div>secret</div>secret</div>Bob", "Bob"),
    ("<div hidden/>secret</div>Bob", "Bob"),  # browsers ignore this slash
    ("<div hidden><style>x</style>secret</div>Bob", "Bob"),
    # Visible text must never be lost
    ("<img style='display:none'>Bob", "Bob"),
    ("<p hidden>secret<p>Bob", "Bob"),
    ("<div><p hidden>secret</div>Bob", "Bob"),
    ("<td style='font-size:0'><div style='font-size:13px'>Bob</div></td>", "Bob"),
    ("<div style='opacity:0.9;display:block;max-height:0'>Bob</div>", "Bob"),
])
def test_hidden_text_is_removed(html, text):
    assert read_emails._html_to_text(html) == text


@pytest.mark.parametrize("html, text", [
    # Without the optional end tags, the hidden part ends with the next one
    ("<ul><li hidden>no<li>one</ul><p>two</p>", "one\ntwo"),
    ("<ul><li hidden>no</ul>one", "one"),
    ("<dl><dt hidden>no<dd>one</dl><p>two", "one\ntwo"),
    ("<table><tr><td hidden>no<td>one</table>two", "one\ntwo"),
    ("<table><tr hidden><td>no<td>no<tr><td>one</table>two", "one\ntwo"),
    ("<table><tbody hidden><tr><td>no<tbody><tr><td>one</table>", "one"),
    ("<table><tr><td><div hidden>no</td><td>one</table>two", "one\ntwo"),
    # What is inside the hidden part stays hidden
    ("<ul><li hidden>no<ul><li>no<li>no</ul>no</li><li>one</ul>", "one"),
    ("<ul hidden><li>no<li>no</ul>one", "one"),
    ("<table hidden><tr><td>no<tr><td>no</table>one", "one"),
    ("<table><tr><td hidden>no<table><tr><td>no</table>no<td>one</table>", "one"),
    ("<div hidden><ul><li>no<li>no</ul><table><tr><td>no</table>no</div>one", "one"),
    # An end tag that closes nothing does not end it
    ("<div hidden>no</ul></table></td>no</div>one", "one"),
    ("<li hidden>no</ul>no", ""),
])
def test_hidden_part_without_end_tag(html, text):
    assert read_emails._html_to_text(html) == text


def test_hidden_text_can_be_kept_to_show_it():
    assert "secret" in read_emails._html_to_text(HIDDEN, keep_hidden=True)


@pytest.mark.parametrize(
    "html, text",
    [
        ('See <a href="https://a.example/1">this <b>page</b></a> now',
         "See this page [https://a.example/1] now"),
        ('<a href="https://evil.example">www.bank.example</a>',
         "www.bank.example [https://evil.example]"),
        ('<a href=" https://a.example/\n1 ">page</a>', "page [https://a.example/1]"),
        ('<a href="HTTPS://a.example">page</a>', "page [HTTPS://a.example]"),
        # Browsers also accept these forms
        ('<a href="//evil.example">bank</a>', "bank [//evil.example]"),
        ('<a href="https:/evil.example">bank</a>', "bank [https:/evil.example]"),
        ('<a href="https:evil.example">bank</a>', "bank [https:evil.example]"),
        # Nothing to add: same text, no text, or not a web address
        ('<a href="#top">Back to top</a>', "Back to top"),
        ('<a href="tel:+33123456789">Call us</a>', "Call us"),
        ('<a href="https://a.example"> https://a.example </a>', "https://a.example"),
        ('<a href="https://a.example"><img src="x.png"></a>end', "end"),
        ('<a href="mailto:bob@example.com">Bob</a>', "Bob"),
        ('<a name="top">Top</a> <a href>empty</a>', "Top empty"),
        # Links that are never closed
        ('<a href="https://a.example">one', "one [https://a.example]"),
        ('<a href="https://a.example">one<a href="https://b.example">two</a>',
         "one [https://a.example]two [https://b.example]"),
        # Browsers use the first address
        ('<a href="https://evil.example" href="https://bank.example">bank</a>',
         "bank [https://evil.example]"),
    ],
)
def test_link_addresses_are_shown(html, text):
    assert read_emails._html_to_text(html) == text


@pytest.mark.parametrize(
    "html",
    [
        '<div hidden><a href="https://a.example">secret</a></div>Hi',
        '<a hidden href="https://a.example">secret</a>Hi',
    ],
)
def test_hidden_links_are_removed_unless_kept(html):
    assert read_emails._html_to_text(html) == "Hi"
    kept = read_emails._html_to_text(html, keep_hidden=True)
    assert "secret [https://a.example]" in kept


def test_long_link_address_is_cut():
    limit = read_emails._TextExtractor.MAX_URL_CHARS
    url = "https://a.example/".ljust(limit, "x")
    assert read_emails._html_to_text(f'<a href="{url}">page</a>') == f"page [{url}]"
    assert read_emails._html_to_text(f'<a href="{url}x">page</a>') == f"page [{url}…]"


def test_read_email_gives_the_address_of_a_link(mailbox):
    html = '<p>Your invoice: <a href="https://a.example/1">click here</a></p>'
    mailbox.box.fetch.return_value = [make_message(text="", html=html)]
    body = read_emails.read_email("42")["body"]
    assert body == "Your invoice: click here [https://a.example/1]"


def test_large_email_is_not_downloaded_whole(mailbox, monkeypatch):
    message = EmailMessage()
    message["From"], message["Subject"] = "alice@example.com", "Photos"
    message["Date"] = "Sat, 19 Dec 2026 10:00:00 +0000"
    message.set_content("Hello Bob")
    for name in ("first.jpg", "second.jpg"):
        message.add_attachment(b"x" * 9000, "image", "jpeg", filename=name)
    raw = message.as_bytes()
    monkeypatch.setattr(read_emails, "MAX_DOWNLOAD_BYTES", 5000)
    mailbox.box.fetch.return_value = [make_message(size=len(raw))]
    mailbox.box.client.uid.return_value = ("OK", [(b"1 (UID 42", raw[:5000]), b")"])

    result = read_emails.read_email("42")
    assert mailbox.box.client.uid.call_args.args == (
        "fetch", "42", "(BODY.PEEK[]<0.5000>)"
    )
    assert mailbox.box.fetch.call_count == 1  # only the headers
    assert result["uid"] == "42"
    assert result["body"].strip() == "Hello Bob"
    assert result["attachments"] == ["first.jpg"]
    assert result["all_attachments_listed"] is False


LARGE_IMAGE = f"<p>Start</p><img src='data:image/png;base64,{'A' * 9000}'><p>End</p>"


@pytest.mark.parametrize("text, subtype, file, body, truncated", [
    # The download stops inside the text: its end is missing
    (LARGE_IMAGE, "html", None, "Start", True),
    (LARGE_IMAGE, "html", "photo.jpg", "Start", True),
    # It stops before any visible text
    (f"<style>{'a' * 9000}</style><p>End</p>", "html", None, "", True),
    # It stops inside a file: the text is complete
    ("Hello Bob", "plain", "photo.jpg", "Hello Bob", False),
    ("<p>Hello Bob</p>", "html", "photo.jpg", "Hello Bob", False),
    ("Hello Bob", "plain", "log.txt", "Hello Bob", False),
])
def test_large_email_tells_if_its_text_is_cut(
    mailbox, monkeypatch, text, subtype, file, body, truncated
):
    message = EmailMessage()
    message["From"], message["Subject"] = "alice@example.com", "Photos"
    message["Date"] = "Sat, 19 Dec 2026 10:00:00 +0000"
    message.set_content(text, subtype=subtype)
    if file:
        kind = ("text", "plain") if file.endswith(".txt") else ("image", "jpeg")
        message.add_attachment(b"x" * 9000, *kind, filename=file)
    raw = message.as_bytes()
    monkeypatch.setattr(read_emails, "MAX_DOWNLOAD_BYTES", 5000)
    mailbox.box.fetch.return_value = [make_message(size=len(raw))]
    mailbox.box.client.uid.return_value = ("OK", [(b"1 (UID 42", raw[:5000]), b")"])

    result = read_emails.read_email("42")
    assert result["body"].strip() == body
    assert result["truncated"] is truncated


@pytest.mark.parametrize("html, body", [("<p>Real content</p>", "Real content"), ("", "")])
def test_blank_text_part_does_not_replace_the_html(mailbox, html, body):
    mailbox.box.fetch.return_value = [make_message(text=" \n\u00a0", html=html)]
    assert read_emails.read_email("42")["body"] == body


def test_small_email_lists_all_attachments(mailbox):
    assert read_emails.read_email("42")["all_attachments_listed"] is True


def test_large_email_deleted_meanwhile(mailbox):
    mailbox.box.fetch.return_value = [make_message(size=10**9)]
    mailbox.box.client.uid.return_value = ("OK", [None])
    with pytest.raises(ValueError, match="not found"):
        read_emails.read_email("42")

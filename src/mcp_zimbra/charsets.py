"""Read the emails with an unusable charset or an invalid header.

imap_tools only handles the charsets that Python does not know. A few others exist
but always fail, such as "undefined", and so do some invalid headers: without this,
one email with such a subject or sender would make the whole search fail.
"""
import codecs
from email.errors import HeaderParseError
from email.header import Header
from email.header import decode_header as _decode_header
from email.message import Message
from typing import Any

import imap_tools.message
import imap_tools.utils
from imap_tools.utils import EmailAddress

# Not used by real emails, and one large text would freeze the server for minutes
SLOW_CHARSETS = {"punycode"}

_decode_value = imap_tools.utils.decode_value
_parse_email_addresses = imap_tools.utils.parse_email_addresses
_get_content_charset = Message.get_content_charset


def decode_header(header: str | Header) -> list[tuple[Any, str | None]]:
    """Same as in Python, but keep the header as it is if its base64 is invalid."""
    try:
        return _decode_header(header)
    except HeaderParseError:
        return [(str(header), None)]


def decode_value(value: str | bytes, encoding: str | None = None) -> str:
    """Same as in imap_tools, but read the text as UTF-8 if the charset is unusable."""
    try:
        if encoding and codecs.lookup(encoding).name in SLOW_CHARSETS:
            encoding = None
    except (LookupError, ValueError):
        encoding = None
    try:
        return _decode_value(value, encoding)
    except ValueError:  # includes UnicodeError
        return _decode_value(value)


def parse_email_addresses(raw_header: str | Header) -> tuple[EmailAddress, ...]:
    """Same as in imap_tools, but accept thousands of nested groups ("a:a:a:...")."""
    try:
        return _parse_email_addresses(raw_header)
    except RecursionError:
        # Not an empty result: send_draft must not think that there is no Cc
        return (EmailAddress(name="", email=""),)


def get_content_charset(self: Message, failobj: Any = None) -> Any:
    """Same as in Python, but ignore a charset with a null character."""
    try:
        return _get_content_charset(self, failobj)
    except ValueError:
        return failobj


def install() -> None:
    """Make imap_tools use them for the headers, the texts and the file names."""
    # Each module has its own reference to these functions: replace all of them
    imap_tools.message.decode_header = decode_header
    imap_tools.message.decode_value = decode_value
    imap_tools.message.parse_email_addresses = parse_email_addresses
    imap_tools.utils.decode_header = decode_header
    imap_tools.utils.decode_value = decode_value
    imap_tools.utils.parse_email_addresses = parse_email_addresses
    # imap_tools calls this one on the messages of Python
    Message.get_content_charset = get_content_charset  # type: ignore[method-assign, assignment]

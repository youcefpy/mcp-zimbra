"""Read the emails that announce an unusable charset.

imap_tools only handles the charsets that Python does not know. A few others exist
but always fail, such as "undefined": without this, one email with such a subject
would make the whole search fail.
"""
import codecs

import imap_tools.message
import imap_tools.utils

# Not used by real emails, and one large text would freeze the server for minutes
SLOW_CHARSETS = {"punycode"}

_decode_value = imap_tools.utils.decode_value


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


def install() -> None:
    """Make imap_tools use it for the headers, the texts and the file names."""
    imap_tools.message.decode_value = decode_value
    imap_tools.utils.decode_value = decode_value

"""Connections to the mail servers, with their certificate always verified.

Without an explicit context, imaplib and smtplib accept any certificate: someone on
the network could pretend to be the mail server and read the passwords.
"""
import logging
import ssl
from contextlib import suppress
from imaplib import IMAP4
from typing import Any

import imap_tools

from mcp_zimbra import charsets

logger = logging.getLogger(__name__)

charsets.install()


def tls_context() -> ssl.SSLContext:
    """Verify the certificate and the host name of the server."""
    return ssl.create_default_context()


class MailBox(imap_tools.MailBox):
    """Use this class, never the one of imap_tools, which verifies nothing."""

    def __init__(self, host: str, port: int = 993, timeout: float | None = None) -> None:
        options: dict[str, Any] = {"timeout": timeout, "ssl_context": tls_context()}
        super().__init__(host, port, **options)

    def __exit__(self, *error: object) -> None:
        """Close the connection, without hiding the result of the work.

        The work is already done, or its own error matters more: an error here
        would look like a failure, and the assistant could do the work twice.
        """
        try:
            self.logout()
        except (imap_tools.ImapToolsError, IMAP4.error, OSError) as problem:
            logger.warning("IMAP connection not closed properly: %s", problem)
            with suppress(OSError):  # imaplib leaves it open after an error
                self.client.shutdown()

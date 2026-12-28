"""Connections to the mail servers, with their certificate always verified.

Without an explicit context, imaplib and smtplib accept any certificate: someone on
the network could pretend to be the mail server and read the passwords.
"""
import ssl
from typing import Any

import imap_tools


def tls_context() -> ssl.SSLContext:
    """Verify the certificate and the host name of the server."""
    return ssl.create_default_context()


class MailBox(imap_tools.MailBox):
    """Use this class, never the one of imap_tools, which verifies nothing."""

    def __init__(self, host: str, port: int = 993, timeout: float | None = None) -> None:
        options: dict[str, Any] = {"timeout": timeout, "ssl_context": tls_context()}
        super().__init__(host, port, **options)

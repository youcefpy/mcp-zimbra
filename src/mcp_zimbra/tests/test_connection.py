"""The password must never reach a mail server whose certificate is not valid."""
import asyncio
import datetime
import logging
import re
import socket
import ssl
import threading
from email.message import EmailMessage
from imaplib import IMAP4
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

import mcp_zimbra
from mcp_zimbra import login as login_module
from mcp_zimbra.connection import MailBox
from mcp_zimbra.tools import create_drafts, send_emails

EMAIL, PASSWORD = "user@example.com", "my-mailbox-password"


def write_certificate(path, host):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.datetime.now(datetime.UTC)
    day = datetime.timedelta(days=1)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - day)
        .not_valid_after(now + day)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(
        certificate.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


@pytest.fixture
def mail_server(tmp_path):
    """Start TLS servers on localhost, and record all they receive."""
    sockets, received = [], []

    def answer(client, context, greeting):
        try:
            with context.wrap_socket(client, server_side=True) as tls:
                tls.sendall(greeting)
                while data := tls.recv(1000):
                    received.append(data)
                    tag = data.split()[0]
                    if b"CAPABILITY" in data:
                        tls.sendall(b"* CAPABILITY IMAP4REV1\r\n")
                    tls.sendall(tag + b" OK done\r\n")
        except OSError:  # the client refused the certificate
            client.close()

    def start(certificate_host, greeting=b"* OK ready\r\n"):
        path = tmp_path / "server.pem"
        write_certificate(path, certificate_host)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(path)
        server = socket.create_server(("127.0.0.1", 0))
        sockets.append(server)

        def serve():
            while True:
                try:
                    client, _ = server.accept()
                except OSError:  # closed at the end of the test
                    return
                answer(client, context, greeting)

        threading.Thread(target=serve, daemon=True).start()
        return server.getsockname()[1], path, received

    yield start
    for server in sockets:
        server.close()


def test_imap_refuses_an_unknown_certificate(mail_server):
    port, _, received = mail_server("localhost")
    with pytest.raises(ssl.SSLCertVerificationError):
        MailBox("localhost", port, timeout=5).login(EMAIL, PASSWORD)
    assert received == []


def test_imap_refuses_the_certificate_of_another_host(mail_server, monkeypatch):
    port, path, received = mail_server("other.example.com")
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    with pytest.raises(ssl.SSLCertVerificationError, match="mismatch"):
        MailBox("localhost", port, timeout=5).login(EMAIL, PASSWORD)
    assert received == []


def test_imap_accepts_a_trusted_certificate(mail_server, monkeypatch):
    port, path, received = mail_server("localhost")
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    mailbox = MailBox("localhost", port, timeout=5)
    mailbox.login(EMAIL, PASSWORD, initial_folder=None)
    mailbox.client.shutdown()
    assert PASSWORD.encode() in b"".join(received)


def test_smtp_refuses_an_unknown_certificate(mail_server, monkeypatch):
    port, _, received = mail_server("localhost", b"220 ready\r\n")
    monkeypatch.setattr(send_emails, "SMTP_HOST", "localhost")
    monkeypatch.setattr(send_emails, "SMTP_PORT", port)
    with (
        patch.object(send_emails, "_save_to_sent") as save,
        pytest.raises(ssl.SSLCertVerificationError),
    ):
        send_emails._send(EMAIL, PASSWORD, EMAIL, EmailMessage())
    save.assert_not_called()
    assert received == []


def test_refused_certificate_is_logged(provider, flow, monkeypatch, caplog):
    _, rid = flow
    error = ssl.SSLCertVerificationError("self-signed certificate")
    web = TestClient(Starlette(routes=[
        Route("/login", login_module.login_page, methods=["POST"])
    ]))
    with (
        patch.object(login_module, "verify_credentials", side_effect=error),
        caplog.at_level(logging.ERROR),
    ):
        response = web.post(
            "/login", data={"rid": rid, "email": EMAIL, "password": PASSWORD}
        )
    assert response.status_code == 503
    assert "Certificate of the mail server refused" in caplog.text
    assert PASSWORD not in caplog.text


@pytest.fixture(params=[
    {"side_effect": IMAP4.abort("socket error: EOF")},
    {"side_effect": TimeoutError("slow")},
    {"return_value": ("NO", [b"Internal error"])},  # MailboxLogoutError
])
def broken_logout(request):
    """An IMAP client that works, until the connection is closed."""
    with patch.object(MailBox, "_get_mailbox_client") as get_client:
        client = get_client.return_value
        client._simple_command.return_value = ("OK", [b"done"])
        client.select.return_value = ("OK", [b"0"])
        client.append.return_value = ("OK", [b"done"])
        client.logout.configure_mock(**request.param)
        yield client


def test_a_saved_draft_is_not_reported_as_a_failure(broken_logout, monkeypatch):
    """Otherwise, the assistant tries again and saves the draft twice."""
    monkeypatch.setattr(create_drafts, "_get_credentials", lambda: (EMAIL, PASSWORD))
    folder = SimpleNamespace(name="Drafts", delim="/", flags=("\\Drafts",))
    with patch("imap_tools.folder.MailBoxFolderManager.list", return_value=[folder]):
        result = asyncio.run(create_drafts.create_draft("bob@example.com", "Hi", "Hello"))
    assert result["status"] == "draft_saved"
    broken_logout.append.assert_called_once()
    broken_logout.shutdown.assert_called_once()


def test_the_first_error_is_not_hidden_by_the_closing(broken_logout):
    with (
        pytest.raises(ValueError, match="real problem"),
        MailBox("imap.example.com").login(EMAIL, PASSWORD),
    ):
        raise ValueError("the real problem")


def test_every_connection_verifies_the_certificate():
    """A new tool must not use the classes that accept any certificate."""
    root = Path(mcp_zimbra.__file__).parent
    for file in root.rglob("*.py"):
        if file.name == "connection.py" or "tests" in file.parts:
            continue
        source = file.read_text(encoding="utf-8")
        assert not re.search(r"from imap_tools import .*\bMailBox", source), file
        for call in re.findall(r"SMTP_SSL\(.*?\) as", source, re.DOTALL):
            assert "context=tls_context()" in call, file

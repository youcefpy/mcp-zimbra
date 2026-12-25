import os
import re

from dotenv import load_dotenv

load_dotenv()


def _env_int(name: str) -> int:
    return int(os.environ[name])


IMAP_HOST = os.getenv("IMAP_HOST")
IMAP_USER = os.getenv("IMAP_USER")
IMAP_PASSWORD = os.getenv("IMAP_PASSWORD")
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.mail.ovh.net")
SMTP_PORT = _env_int("SMTP_PORT")

REQUEST_TTL_SECONDS = _env_int("REQUEST_TTL_SECONDS")
MAX_BODY_CHARS = _env_int("MAX_BODY_CHARS")
MAX_LIMIT = _env_int("MAX_LIMIT")
MAX_ATTACHMENT_BYTES = _env_int("MAX_ATTACHMENT_BYTES")
PREVIEW_CHARS = _env_int("PREVIEW_CHARS")
MAX_BATCH = _env_int("MAX_BATCH")
MAX_SHOWN = _env_int("MAX_SHOWN")
CHUNK = _env_int("CHUNK")

SEND = os.environ["SEND_LABEL"]
CANCEL = os.environ["CANCEL_LABEL"]
DELETE = os.environ["DELETE_LABEL"]
CONFIRM_KEY = os.environ["CONFIRM_KEY"]
MPMCP = os.environ["MCP_PROTOCOL_VERSION"]

ACCOUNT = (
    os.environ["TEST_ACCOUNT_EMAIL"],
    os.environ["TEST_ACCOUNT_PASSWORD"],
)

ALLOWED_REDIRECT_URIS = {
    uri.strip()
    for uri in os.environ["ALLOWED_REDIRECT_URIS"].split(",")
    if uri.strip()
}
LOOPBACK_HOSTS = {
    host.strip()
    for host in os.environ["LOOPBACK_HOSTS"].split(",")
    if host.strip()
}

# Values are searched by folder special-use flag, with names as a fallback.
FOLDER_NAMES = {
    "\\Trash": tuple(os.environ["TRASH_FOLDER_NAMES"].split(",")),
    "\\Junk": tuple(os.environ["JUNK_FOLDER_NAMES"].split(",")),
    "\\Drafts": tuple(os.environ["DRAFTS_FOLDER_NAMES"].split(",")),
    "\\Sent": tuple(os.environ["SENT_FOLDER_NAMES"].split(",")),
}

FILENAME_PATTERN = re.compile(os.environ["FILENAME_PATTERN"])

import os
import re

from dotenv import load_dotenv

load_dotenv()

IMAP_HOST = "imap.mail.ovh.net"
IMAP_USER =os.getenv("IMAP_USER")
IMAP_PASSWORD = os.getenv("IMAP_PASSWORD")
REQUEST_TTL_SECONDS=300

MAX_BODY_CHARS = 10_000

MAX_LIMIT = 50

SMTP_HOST = "smtp.mail.ovh.net"
SMTP_PORT = 465

MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # 5 MB
FILENAME_PATTERN = re.compile(r"^[\w][\w .\-()]{0,99}$")


PREVIEW_CHARS = 500
SEND = "Send"
CANCEL = "Cancel"
CONFIRM_KEY = "confirm"

ACCOUNT = ("user@example.com", "secret")
MPMCP = "2026-07-28" # latest protocol mcp

ALLOWED_REDIRECT_URIS = {
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "https://callback.mistral.ai/v1/integrations_auth/oauth2_callback",
    "https://chatgpt.com/connector/oauth/hi9dTw_WXqmL",
}
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}

MAX_BATCH = 50
MAX_SHOWN = 10
DELETE, CANCEL = "Delete", "Cancel"
# Special-use flag of each folder, with the usual names as a fallback
FOLDER_NAMES = {
    "\\Trash": ("trash", "corbeille"),
    "\\Junk": ("junk", "spam", "indésirables"),
    "\\Drafts": ("drafts", "brouillons"),
}

MAX_SHOWN = 10
CHUNK = 200  # messages per IMAP command, so that a full Trash stays within limits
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
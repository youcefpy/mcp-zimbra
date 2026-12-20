import os

from dotenv import load_dotenv

load_dotenv()

IMAP_HOST = "imap.mail.ovh.net"
IMAP_USER =os.getenv("IMAP_USER")
IMAP_PASSWORD = os.getenv("IMAP_PASSWORD")
REQUEST_TTL_SECONDS=300

MAX_BODY_CHARS = 10_000

MAX_LIMIT = 50

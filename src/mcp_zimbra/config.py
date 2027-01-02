import os

from dotenv import load_dotenv

from mcp_zimbra.crypto import encrypt

load_dotenv()


def _env(name: str, default: str) -> str:
    """An empty value counts as missing."""
    return os.getenv(name) or default


def _env_int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _env_list(name: str, default: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in _env(name, default).split(",") if item.strip())


# No default: passwords must never go to a server that was not chosen
IMAP_HOST = os.getenv("IMAP_HOST", "")
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = _env_int("SMTP_PORT", 465)

# Only this computer can connect by default. The Docker image uses 0.0.0.0.
SERVER_HOST = _env("SERVER_HOST", "127.0.0.1")
BASE_URL = _env("BASE_URL", "http://localhost:8000")

# Avoid DEBUG in production: the libraries may log private data
LOG_LEVEL = _env("LOG_LEVEL", "WARNING").upper()

REQUEST_TTL_SECONDS = _env_int("REQUEST_TTL_SECONDS", 300)
MAX_BODY_CHARS = _env_int("MAX_BODY_CHARS", 10_000)
MAX_DOWNLOAD_BYTES = _env_int("MAX_DOWNLOAD_BYTES", 1_000_000)
MAX_REGISTRATIONS = _env_int("MAX_REGISTRATIONS", 20)
MAX_LIMIT = _env_int("MAX_LIMIT", 50)
PREVIEW_CHARS = _env_int("PREVIEW_CHARS", 500)
MAX_BATCH = _env_int("MAX_BATCH", 50)
MAX_SHOWN = _env_int("MAX_SHOWN", 10)
CHUNK = _env_int("CHUNK", 200)

SEND = _env("SEND_LABEL", "Send")
CANCEL = _env("CANCEL_LABEL", "Cancel")
DELETE = _env("DELETE_LABEL", "Delete")
CONFIRM_KEY = _env("CONFIRM_KEY", "confirm")

# Always allowed. The ALLOWED_REDIRECT_URIS variable adds others.
ALLOWED_REDIRECT_URIS = {
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
    "https://callback.mistral.ai/v1/integrations_auth/oauth2_callback",
}
LOOPBACK_HOSTS = set(_env_list("LOOPBACK_HOSTS", "localhost,127.0.0.1,::1"))

# Values are searched by folder special-use flag, with names as a fallback.
FOLDER_NAMES = {
    "\\Trash": _env_list("TRASH_FOLDER_NAMES", "trash,corbeille"),
    "\\Junk": _env_list("JUNK_FOLDER_NAMES", "junk,spam,indésirables"),
    "\\Drafts": _env_list("DRAFTS_FOLDER_NAMES", "drafts,brouillons"),
    "\\Sent": _env_list("SENT_FOLDER_NAMES", "sent,envoyés"),
}


def check_required() -> None:
    """Stop at startup, not at the first login, when a setting is missing."""
    required = {
        "IMAP_HOST": IMAP_HOST,
        "SMTP_HOST": SMTP_HOST,
        "ENCRYPTION_KEY": os.getenv("ENCRYPTION_KEY"),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise SystemExit(f"Missing configuration: set {' and '.join(missing)}")
    try:
        encrypt("check")
    except ValueError:  # for example the value of .env-example, never replaced
        raise SystemExit(
            "Invalid ENCRYPTION_KEY: generate one with the command in the README"
        ) from None

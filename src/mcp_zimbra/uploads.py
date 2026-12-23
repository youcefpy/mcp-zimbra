"""Short-lived file uploads, so the assistant never has to type a file."""
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import HTMLResponse

MAX_FILE_BYTES = 5 * 1024 * 1024
TTL_SECONDS = 600
MAX_PENDING_PER_USER = 3
FORM = """<!doctype html><meta charset="utf-8"><title>Upload a file</title>
<form method="post" enctype="multipart/form-data">
  <input type="file" name="file" required>
  <button>Upload</button>
</form>"""


@dataclass
class Upload:
    owner: str
    expires_at: float
    filename: str = ""
    content: bytes = b""


class UploadStore:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._uploads: dict[str, Upload] = {}

    def create(self, owner: str) -> str:
        self._purge()
        mine = [key for key, item in self._uploads.items() if item.owner == owner]
        for key in mine[: max(0, len(mine) - MAX_PENDING_PER_USER + 1)]:
            del self._uploads[key]
        file_id = secrets.token_urlsafe(32)
        self._uploads[file_id] = Upload(owner, self._clock() + TTL_SECONDS)
        return file_id

    def is_open(self, file_id: str) -> bool:
        self._purge()
        item = self._uploads.get(file_id)
        return item is not None and not item.content

    def save(self, file_id: str, filename: str, content: bytes) -> None:
        item = self._uploads[file_id]
        item.filename, item.content = filename, content

    def get(self, file_id: str, owner: str) -> tuple[bytes, str]:
        self._purge()
        item = self._uploads.get(file_id)
        if item is None or item.owner != owner or not item.content:
            raise ValueError("No uploaded file for this id: create a new upload link")
        return item.content, item.filename

    def discard(self, file_id: str) -> None:
        self._uploads.pop(file_id, None)

    def _purge(self) -> None:
        now = self._clock()
        self._uploads = {k: v for k, v in self._uploads.items() if v.expires_at > now}


upload_store = UploadStore()


def clean_filename(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    printable = "".join(char for char in base if char.isprintable())
    return printable.strip()[-150:]  # cut from the start to keep the extension


async def upload_page(request: Request) -> HTMLResponse:
    file_id = request.query_params.get("ticket", "")
    if not upload_store.is_open(file_id):
        return HTMLResponse("Link invalid or expired.", status_code=404)
    if request.method == "GET":
        return HTMLResponse(FORM)
    # Checked before reading the body, so a huge upload is refused early
    length = int(request.headers.get("content-length") or 0)
    if not 0 < length <= MAX_FILE_BYTES:
        return HTMLResponse("File too large (5 MB maximum).", status_code=413)
    async with request.form() as form:
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            return HTMLResponse("No file received.", status_code=400)
        upload_store.save(file_id, clean_filename(file.filename), await file.read())
    return HTMLResponse("File received. Go back to your assistant.")

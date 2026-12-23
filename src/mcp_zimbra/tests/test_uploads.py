from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp_zimbra import common, uploads
from mcp_zimbra.tools.upload_file import create_upload_link
from mcp_zimbra.uploads import UploadStore


@pytest.fixture(autouse=True)
def isolated_uploads(monkeypatch):
    monkeypatch.setattr(common, "get_access_token", lambda: SimpleNamespace(token="t"))
    monkeypatch.setattr(
        common.auth, "get_credentials", lambda token: ("me@example.com", "x")
    )

def test_only_the_owner_can_get_the_file():
    store = UploadStore()
    file_id = store.create("me@example.com")
    store.save(file_id, "cv.pdf", b"%PDF")
    assert store.get(file_id, "me@example.com") == (b"%PDF", "cv.pdf")
    with pytest.raises(ValueError):
        store.get(file_id, "other@example.com")


def test_link_expires():
    now = [0.0]
    store = UploadStore(clock=lambda: now[0])
    file_id = store.create("me@example.com")
    now[0] = 601
    assert not store.is_open(file_id)


def test_page_accepts_one_upload_only():
    app = Starlette(routes=[Route("/upload", uploads.upload_page, methods=["GET", "POST"])])
    client = TestClient(app)
    link = create_upload_link()
    url = f"/upload?ticket={link['file_id']}"
    assert client.get(url).status_code == 200
    assert client.post(url, files={"file": ("../Lettre é.docx", b"data")}).status_code == 200
    assert uploads.upload_store.get(link["file_id"], "me@example.com") == (b"data", "Lettre é.docx")
    assert client.post(url, files={"file": ("other.pdf", b"x")}).status_code == 404


def test_too_large_file_is_refused():
    app = Starlette(routes=[Route("/upload", uploads.upload_page, methods=["GET", "POST"])])
    url = f"/upload?ticket={create_upload_link()['file_id']}"
    big = b"0" * (uploads.MAX_FILE_BYTES + 1)
    assert TestClient(app).post(url, files={"file": ("big.pdf", big)}).status_code == 413
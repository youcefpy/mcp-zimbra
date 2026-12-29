"""The login page names the assistant that asks for access."""
import re
import time
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from mcp_zimbra import login as login_module
from mcp_zimbra.config import ALLOWED_REDIRECT_URIS

CLAUDE = "https://claude.ai/api/mcp/auth_callback"


def requester(page: str) -> str:
    found = re.search(r"Access requested by: <strong>(.*?)</strong>", page)
    assert found
    return found[1]


@pytest.mark.parametrize("uri, name", [
    (CLAUDE, "Claude"),
    ("https://claude.com/api/mcp/auth_callback", "Claude"),
    ("https://chatgpt.com/connector/oauth/abc123", "ChatGPT"),
    ("https://callback.mistral.ai/v1/integrations_auth/oauth2_callback", "Mistral"),
    # Unknown: the host is shown
    ("http://localhost:6274/oauth/callback", "localhost"),
    ("http://127.0.0.1:5555/callback", "127.0.0.1"),
    ("http://[::1]:5555/callback", "::1"),
    ("https://app.example/claude", "app.example"),
    # Lookalikes never get the name of an assistant
    ("https://claude.evil.example/cb", "claude.evil.example"),
    ("https://claude.ai.evil.example/cb", "claude.ai.evil.example"),
    ("https://claude.ai@evil.example/cb", "evil.example"),
    ("https://x.example/a.mistral.b", "x.example"),
    # No host: the whole address is shown
    ("myapp:/callback", "myapp:/callback"),
])
def test_name_of_the_requester(uri, name):
    assert requester(login_module._render_form("rid", uri)) == name


@pytest.mark.parametrize("uri", sorted(ALLOWED_REDIRECT_URIS))
def test_assistants_that_are_always_allowed_have_a_name(uri):
    assert requester(login_module._render_form("rid", uri)) in {"Claude", "Mistral"}


def test_the_requester_is_escaped():
    page = login_module._render_form("rid", "https://<b>app.example/cb")
    assert requester(page) == "&lt;b&gt;app.example"


def test_the_name_stays_after_an_error(monkeypatch):
    params = SimpleNamespace(redirect_uri=CLAUDE)
    pending = {"r1": (None, params, time.time() + 60)}
    monkeypatch.setattr(login_module, "auth", SimpleNamespace(pending=pending))
    web = TestClient(Starlette(routes=[
        Route("/login", login_module.login_page, methods=["GET", "POST"])
    ]))
    assert requester(web.get("/login?rid=r1").text) == "Claude"

    # Refused before any connection to the mail server
    answer = web.post("/login", data={"rid": "r1", "email": "short-name", "password": "x"})
    assert "Enter your full email address." in answer.text
    assert requester(answer.text) == "Claude"

import asyncio
import html
import logging
import ssl
import time
from imaplib import IMAP4
from urllib.parse import urlsplit

from dotenv import load_dotenv

# from fastmcp import Client
from imap_tools import ImapToolsError
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, RedirectResponse, Response

from mcp_zimbra.auth import verify_credentials
from mcp_zimbra.common import EMAIL_PATTERN, _has_control_characters, auth
from mcp_zimbra.ratelimit import FailureLimiter

load_dotenv()

logger = logging.getLogger(__name__)

email_limiter = FailureLimiter(max_failures=5, window_seconds=15 * 60)
ip_limiter = FailureLimiter(max_failures=20, window_seconds=15 * 60)

# (rid, email, password) -> login in progress, or that has just succeeded
attempts: dict[tuple[str, str, str], asyncio.Task[Response]] = {}
KEEP_SUCCESS_SECONDS = 10

# Exact hosts only: a lookalike such as claude.evil.example must not get a name
ASSISTANT_NAMES = {
    "claude.ai": "Claude",
    "claude.com": "Claude",
    "chatgpt.com": "ChatGPT",
    "callback.mistral.ai": "Mistral",
}


LOGIN_CSS = """
:root {
  color-scheme: light dark;
  --bg: #f3f5f8; --card: #ffffff; --text: #1b2430; --muted: #5a6675;
  --border: #8590a0; --line: #dde2e9; --accent: #1f5fbf; --accent-hover: #194e9e;
  --on-accent: #ffffff; --error: #a61b1b; --error-bg: #fdecec;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #12161c; --card: #1b212a; --text: #e8ecf1; --muted: #a3afbd;
    --border: #6b7787; --line: #303947; --accent: #7fb0ff; --accent-hover: #a3c6ff;
    --on-accent: #10203a; --error: #ffb4b4; --error-bg: #3d1f22;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; min-height: 100vh; padding: 24px 16px;
  display: flex; align-items: center; justify-content: center;
  background: var(--bg); color: var(--text);
  font: 16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
main {
  width: 100%; max-width: 420px; padding: 32px;
  background: var(--card); border: 1px solid var(--line); border-radius: 12px;
}
h1 { margin: 0 0 8px; font-size: 1.375rem; line-height: 1.3; }
p { margin: 0 0 16px; }
.note { color: var(--muted); font-size: 0.875rem; }
.requester { padding: 12px 0; border: solid var(--line); border-width: 1px 0; font-size: 0.875rem; }
.requester strong { display: block; font-weight: 600; overflow-wrap: anywhere; }
.error { padding: 10px 12px; border-radius: 8px; background: var(--error-bg); color: var(--error); }
label { display: block; margin-bottom: 16px; font-size: 0.875rem; font-weight: 600; }
input {
  display: block; width: 100%; margin-top: 6px; padding: 10px 12px;
  border: 1px solid var(--border); border-radius: 8px;
  background: var(--card); color: var(--text); font: inherit; font-size: 1rem; font-weight: 400;
}
button {
  width: 100%; margin-top: 8px; padding: 12px; border: 0; border-radius: 8px;
  background: var(--accent); color: var(--on-accent); font: inherit; font-weight: 600; cursor: pointer;
}
button:hover { background: var(--accent-hover); }
input:focus-visible, button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
"""


def _requester_name(redirect_uri: str) -> str:
    """Name the assistant that asks for access, or show its host if it is unknown."""
    host = urlsplit(redirect_uri).hostname
    if host is None:
        return redirect_uri
    return ASSISTANT_NAMES.get(host, host)


def _render_form(rid: str, redirect_uri: str, error: str = "") -> str:
    error_html = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    requester = _requester_name(redirect_uri)
    return f"""<!doctype html>
<html lang="en"><head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Zimbra login</title>
  <style>{LOGIN_CSS}</style>
</head>
<body><main>
  <h1>Connect your OVHcloud Zimbra mailbox</h1>
  <p class="note">This is an independent service, not affiliated with OVHcloud or Zimbra.</p>
  <p class="requester">Access requested by: <strong>{html.escape(requester)}</strong></p>
  {error_html}
  <form method="post" action="/login">
    <input type="hidden" name="rid" value="{html.escape(rid)}">
    <label>Email <input type="email" name="email" autocomplete="username" required></label>
    <label>Password
      <input type="password" name="password" autocomplete="current-password" required></label>
    <button type="submit">Authorize</button>
  </form>
</main></body></html>"""


# The page asks for a password: no other site may frame it, nothing may be kept
# in a cache, and it can load nothing. No form-action: browsers would also apply it
# to the redirect to the assistant.
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
    "Cache-Control": "no-store",
}


def _page(content: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(content, status_code=status_code, headers=PAGE_HEADERS)


def _expired_page() -> HTMLResponse:
    return _page(
        "This login request has expired. Please start again from your assistant.",
        status_code=400,
    )


def _redirect_uri(rid: str) -> str | None:
    """Return the address that asks for access, or None if the request expired."""
    pending = auth.pending.get(rid)
    if pending is None or pending[2] < time.time():
        return None
    return str(pending[1].redirect_uri)


async def login_page(request):
    if request.method != "POST":
        rid = request.query_params.get("rid", "")
        redirect_uri = _redirect_uri(rid)
        if redirect_uri is None:
            return _expired_page()
        return _page(_render_form(rid, redirect_uri))

    form = await request.form()
    rid = str(form.get("rid") or request.query_params.get("rid", ""))
    email = str(form.get("email", ""))
    password = str(form.get("password", ""))
    ip = request.client.host if request.client else "unknown"
    return await _sign_in_once(rid, email, password, ip)


async def _sign_in_once(rid: str, email: str, password: str, ip: str) -> Response:
    """Give the same answer to a form sent twice, for example by a double click.

    The browser only shows the last answer, but a login request is single use.
    """
    key = (rid, email, password)
    attempt = attempts.get(key)
    if attempt is None:
        attempt = asyncio.create_task(_sign_in(rid, email, password, ip))
        attempts[key] = attempt

        def forget(done: asyncio.Task[Response]) -> None:
            if done.cancelled() or done.exception() or done.result().status_code != 302:
                attempts.pop(key, None)  # the user can try again
            else:  # the second click can arrive just after the end
                done.get_loop().call_later(KEEP_SUCCESS_SECONDS, attempts.pop, key, None)

        attempt.add_done_callback(forget)
    # If one request is cancelled, the other one still gets the answer
    return await asyncio.shield(attempt)


async def _sign_in(rid: str, email: str, password: str, ip: str) -> Response:
    redirect_uri = _redirect_uri(rid)
    if redirect_uri is None:
        return _expired_page()

    email_key = email.strip().lower()

    if email_limiter.is_blocked(email_key) or ip_limiter.is_blocked(ip):
        return _page(
            _render_form(rid, redirect_uri, "Too many attempts. Try again later."),
            status_code=429,
        )

    if _has_control_characters(email) or _has_control_characters(password):
        return _page(_render_form(rid, redirect_uri, "Invalid email or password."))

    # The IMAP and SMTP libraries can only send ASCII credentials
    if not (email.isascii() and password.isascii()):
        error = "Accents and other non-ASCII characters are not supported in the email or password."
        return _page(_render_form(rid, redirect_uri, error))

    # Some servers accept a short name, but it cannot be the sender of an email
    if not EMAIL_PATTERN.fullmatch(email):
        error = "Enter your full email address."
        return _page(_render_form(rid, redirect_uri, error))

    # Counted before the check: otherwise, attempts sent at the same time would
    # all pass before the first failure is known
    email_limiter.record_failure(email_key)
    ip_limiter.record_failure(ip)
    try:
        valid = await run_in_threadpool(verify_credentials, email, password)
    except (ImapToolsError, IMAP4.error, OSError) as error:
        if isinstance(error, ssl.SSLCertVerificationError):
            # Not a simple outage: the owner of the server has to know
            logger.error("Certificate of the mail server refused: %s", error)
        email_limiter.cancel_failure(email_key)
        ip_limiter.cancel_failure(ip)
        return _page(
            _render_form(rid, redirect_uri, "Mail server unreachable. Try again."),
            status_code=503,
        )

    if not valid:
        return _page(_render_form(rid, redirect_uri, "Invalid email or password."))
    
    email_limiter.reset(email_key)
    ip_limiter.cancel_failure(ip)

    try:
        redirect_url = await auth.complete_authorization(rid, (email, password))
    except ValueError:  # expired, or used by another login, during the check
        return _expired_page()

    # The address contains the authorization code
    return RedirectResponse(
        redirect_url, status_code=302, headers={"Cache-Control": "no-store"}
    )



##################
# Test Tools
##################

# from fastmcp.client.elicitation import ElicitResult


# async def confirm(message, response_type, params, ctx):
#     print(message)
#     choice = input("Send or Cancel? ").strip()
#     if choice not in ("Send", "Cancel"):
#         return ElicitResult(action="decline")
#     return ElicitResult(action="accept", content={"choice": choice})


# async def main():
#     async with Client("http://localhost:8000/mcp", auth="oauth", elicitation_handler=confirm) as client:
#         # result_search_email = await client.call_tool("search_emails", {"limit": 3})
#         # result_read_email = await client.call_tool("read_email", {"uid": "287"})
#         # print(result_search_email.data)
#         # print(result_read_email.data)
#         # # print(await client.list_tools())

#         # result = await client.call_tool(
#         #     "create_draft",
#         #     {"to": "example@email.com", "subject": "Draft test", "body": "Hello"},
#         # )
#         # print(result.data)
#         result = await client.call_tool(
#             "send_email",
#             {
#                 "to": "example@email.com",
#                 "subject": "MCP send test",
#                 "body": "Hello from my MCP server",
#             },
#         )
#         print(result.data)

# if __name__ == "__main__":
#     asyncio.run(main())
# import asyncio
import html
import time
from imaplib import IMAP4

from dotenv import load_dotenv

# from fastmcp import Client
from imap_tools import MailboxLoginError
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, RedirectResponse

from mcp_zimbra.auth import verify_credentials
from mcp_zimbra.common import _has_control_characters, auth
from mcp_zimbra.ratelimit import FailureLimiter

load_dotenv()


email_limiter = FailureLimiter(max_failures=5, window_seconds=15 * 60)
ip_limiter = FailureLimiter(max_failures=20, window_seconds=15 * 60)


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


def _render_form(rid: str, redirect_uri: str, error: str = "") -> str:
    error_html = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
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
  <p class="requester">Access requested by: <strong>{html.escape(redirect_uri)}</strong></p>
  {error_html}
  <form method="post" action="/login">
    <input type="hidden" name="rid" value="{html.escape(rid)}">
    <label>Email <input type="email" name="email" autocomplete="username" required></label>
    <label>Password
      <input type="password" name="password" autocomplete="current-password" required></label>
    <button type="submit">Authorize</button>
  </form>
</main></body></html>"""


async def login_page(request):
    form = await request.form() if request.method == "POST" else {}
    rid = str(form.get("rid") or request.query_params.get("rid", ""))

    pending = auth.pending.get(rid)
    if pending is None or pending[2] < time.time():
        return HTMLResponse(
            "This login request has expired. Please start again from your assistant.",
            status_code=400,
        )
    redirect_uri = str(pending[1].redirect_uri)

    if request.method != "POST":
        return HTMLResponse(_render_form(rid, redirect_uri))

    email = str(form.get("email", ""))
    password = str(form.get("password", ""))

    ip = request.client.host if request.client else "unknown"
    email_key = email.strip().lower()

    if email_limiter.is_blocked(email_key) or ip_limiter.is_blocked(ip):
        return HTMLResponse(
            _render_form(rid, redirect_uri, "Too many attempts. Try again later."),
            status_code=429,
        )

    if _has_control_characters(email) or _has_control_characters(password):
        return HTMLResponse(_render_form(rid, redirect_uri, "Invalid email or password."))

    # The IMAP and SMTP libraries can only send ASCII credentials
    if not (email.isascii() and password.isascii()):
        error = "Accents and other non-ASCII characters are not supported in the email or password."
        return HTMLResponse(_render_form(rid, redirect_uri, error))

    # Counted before the check: otherwise, attempts sent at the same time would
    # all pass before the first failure is known
    email_limiter.record_failure(email_key)
    ip_limiter.record_failure(ip)
    try:
        valid = await run_in_threadpool(verify_credentials, email, password)
    except (MailboxLoginError, IMAP4.error, OSError):
        email_limiter.cancel_failure(email_key)
        ip_limiter.cancel_failure(ip)
        return HTMLResponse(
            _render_form(rid, redirect_uri, "Mail server unreachable. Try again."),
            status_code=503,
        )

    if not valid:
        return HTMLResponse(_render_form(rid, redirect_uri, "Invalid email or password."))
    
    email_limiter.reset(email_key)
    ip_limiter.cancel_failure(ip)

    redirect_url = await auth.complete_authorization(rid, (email, password))

    return RedirectResponse(redirect_url, status_code=302)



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
#         #     {"to": "youcef.boutiche.dvp@gmail.com", "subject": "Draft test", "body": "Hello"},
#         # )
#         # print(result.data)
#         result = await client.call_tool(
#             "send_email",
#             {
#                 "to": "youcef.boutiche.dvp@gmail.com",
#                 "subject": "MCP send test",
#                 "body": "Hello from my MCP server",
#             },
#         )
#         print(result.data)

# if __name__ == "__main__":
#     asyncio.run(main())
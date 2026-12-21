import asyncio
import html
import time
from imaplib import IMAP4

from dotenv import load_dotenv
from fastmcp import Client
from imap_tools import MailboxLoginError
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, RedirectResponse

from mcp_zimbra.auth import verify_credentials
from mcp_zimbra.common import auth

load_dotenv()


def _render_form(rid: str, redirect_uri: str, error: str = "") -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Zimbra login</title></head>
<body>
  <h2>Connect your OVHcloud Zimbra mailbox</h2>
  <p>This is an independent service, not affiliated with OVHcloud or Zimbra.</p>
  <p>Access requested by: {html.escape(redirect_uri)}</p>
  <p style="color:red">{html.escape(error)}</p>
  <form method="post" action="/login">
    <input type="hidden" name="rid" value="{html.escape(rid)}">
    <p><label>Email <input type="email" name="email" required></label></p>
    <p><label>Password <input type="password" name="password" required></label></p>
    <button type="submit">Authorize</button>
  </form>
</body></html>"""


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

    try:
        valid = await run_in_threadpool(verify_credentials, email, password)
    except (MailboxLoginError, IMAP4.error, OSError):
        return HTMLResponse(
            _render_form(rid, redirect_uri, "Mail server unreachable. Try again."),
            status_code=503,
        )

    if not valid:
        return HTMLResponse(
            _render_form(rid, redirect_uri, "Invalid email or password.")
        )

    redirect_url = await auth.complete_authorization(rid, (email, password))
    return RedirectResponse(redirect_url, status_code=302)


from fastmcp.client.elicitation import ElicitResult


async def confirm(message, response_type, params, ctx):
    print(message)
    choice = input("Send or Cancel? ").strip()
    if choice not in ("Send", "Cancel"):
        return ElicitResult(action="decline")
    return ElicitResult(action="accept", content={"choice": choice})

async def main():
    async with Client("http://localhost:8000/mcp", auth="oauth", elicitation_handler=confirm) as client:
        # result_search_email = await client.call_tool("search_emails", {"limit": 3})
        # result_read_email = await client.call_tool("read_email", {"uid": "287"})
        # print(result_search_email.data)
        # print(result_read_email.data)
        # # print(await client.list_tools())

        # result = await client.call_tool(
        #     "create_draft",
        #     {"to": "youcef.boutiche.dvp@gmail.com", "subject": "Draft test", "body": "Hello"},
        # )
        # print(result.data)
        result = await client.call_tool(
            "send_email",
            {
                "to": "youcef.boutiche.dvp@gmail.com",
                "subject": "MCP send test",
                "body": "Hello from my MCP server",
            },
        )
        print(result.data)

if __name__ == "__main__":
    asyncio.run(main())
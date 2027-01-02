import logging

import fastmcp
from fastmcp import FastMCP

from mcp_zimbra.common import with_clear_login_errors
from mcp_zimbra.config import (
    BASE_URL,
    LOG_LEVEL,
    LOOPBACK_HOSTS,
    SERVER_HOST,
    check_required,
)
from mcp_zimbra.login import auth, login_page
from mcp_zimbra.tools import (
    create_drafts,
    delete_drafts,
    delete_emails,
    delete_spams,
    delete_trash,
    list_drafts,
    list_trash,
    read_emails,
    search_emails,
    send_drafts,
    send_emails,
    sign_out,
)

logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

mcp = FastMCP("Zimbra", auth=auth)

mcp.custom_route("/login", methods=["GET", "POST"])(login_page)


mcp.tool(name="search_emails",annotations={"readOnlyHint": True},)(with_clear_login_errors(search_emails.search_emails))
mcp.tool(name="read_email",annotations={"readOnlyHint":True})(with_clear_login_errors(read_emails.read_email))
mcp.tool(name="list_trash",annotations={"readOnlyHint":True})(with_clear_login_errors(list_trash.list_trash))
mcp.tool(name="list_drafts",annotations={"readOnlyHint":True})(with_clear_login_errors(list_drafts.list_drafts))
mcp.tool(name="create_draft")(with_clear_login_errors(create_drafts.create_draft))
mcp.tool(name="send_email")(with_clear_login_errors(send_emails.send_email))
mcp.tool(name="send_draft")(with_clear_login_errors(send_drafts.send_draft))
mcp.tool(name="delete_drafts")(with_clear_login_errors(delete_drafts.delete_drafts))
mcp.tool(name="delete_spams")(with_clear_login_errors(delete_spams.delete_spams))
mcp.tool(name="delete_emails")(with_clear_login_errors(delete_emails.delete_emails))
mcp.tool(name="delete_trash")(with_clear_login_errors(delete_trash.delete_trash))
mcp.tool(name="sign_out")(sign_out.sign_out)

# mcp.tool(name="list_emails",annotations={"readOnlyHint":True})(list_emails.list_emails)






def main():
    from mcp_zimbra.login import auth
    from mcp_zimbra.storage import persist_from_env

    check_required()
    persist_from_env(auth)
    
    mcp.run(
        transport="http",
        host=SERVER_HOST,
        port=8000,
        # FastMCP only checks the Host header by default on a loopback address
        host_origin_protection=None if SERVER_HOST in LOOPBACK_HOSTS else True,
        allowed_origins=[BASE_URL, *(fastmcp.settings.http_allowed_origins or [])],
    )

if __name__ == "__main__":
    main()
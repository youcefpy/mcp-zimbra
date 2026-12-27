import logging

from fastmcp import FastMCP

from mcp_zimbra.config import LOOPBACK_HOSTS, SERVER_HOST, check_required
from mcp_zimbra.login import auth, login_page
from mcp_zimbra.tools import (
    create_drafts,
    delete_drafts,
    delete_emails,
    delete_spams,
    delete_trash,
    read_emails,
    search_emails,
    send_drafts,
    send_emails,
)

logging.basicConfig(
    level=logging.ERROR,  # ERROR sera aussi affiché
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

mcp = FastMCP("Zimbra", auth=auth)

mcp.custom_route("/login", methods=["GET", "POST"])(login_page)


mcp.tool(name="search_emails",annotations={"readOnlyHint": True},)(search_emails.search_emails)
mcp.tool(name="read_email",annotations={"readOnlyHint":True})(read_emails.read_email)
mcp.tool(name="create_draft")(create_drafts.create_draft)
mcp.tool(name="send_email")(send_emails.send_email)
mcp.tool(name="send_draft")(send_drafts.send_draft)
mcp.tool(name="delete_drafts")(delete_drafts.delete_drafts)
mcp.tool(name="delete_spams")(delete_spams.delete_spams)
mcp.tool(name="delete_emails")(delete_emails.delete_emails)
mcp.tool(name="delete_trash")(delete_trash.delete_trash)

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
    )

if __name__ == "__main__":
    main()
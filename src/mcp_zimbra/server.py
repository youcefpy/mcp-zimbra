import asyncio

from fastmcp import FastMCP

from mcp_zimbra.login import auth, login_page
from mcp_zimbra.zimbra import (
    create_draft,
    list_emails,
    read_email,
    search_emails,
    send_email,
)

mcp = FastMCP("Zimbra", auth=auth)

mcp.custom_route("/login", methods=["GET", "POST"])(login_page)


mcp.tool(name="search_emails",annotations={"readOnlyHint": True},)(search_emails)

mcp.tool(name="list_emails")(list_emails)

mcp.tool(name="read_email")(read_email)

mcp.tool(name="create_draft")(create_draft)

mcp.tool(name="send_email")(send_email)



def main():
    mcp.run(transport="http", host="127.0.0.1", port=8000)

if __name__ == "__main__":
    main()
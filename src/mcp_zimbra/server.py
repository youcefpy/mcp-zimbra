from fastmcp import FastMCP

from mcp_zimbra.login import auth, login_page
from mcp_zimbra.tools import create_drafts, read_emails, search_emails

mcp = FastMCP("Zimbra", auth=auth)

mcp.custom_route("/login", methods=["GET", "POST"])(login_page)


mcp.tool(name="search_emails",annotations={"readOnlyHint": True},)(search_emails.search_emails)
mcp.tool(name="read_email",annotations={"readOnlyHint":True})(read_emails.read_email)
mcp.tool(name="create_draft")(create_drafts.create_draft)

# mcp.tool(name="list_emails",annotations={"readOnlyHint":True})(list_emails.list_emails)



# mcp.tool(name="send_email")(send_email)



def main():
    mcp.run(transport="http", host="127.0.0.1", port=8000)

if __name__ == "__main__":
    main()
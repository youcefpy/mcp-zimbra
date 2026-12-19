from fastmcp import FastMCP

from mcp_zimbra.login import auth, login_page

mcp = FastMCP("Zimbra", auth=auth)

mcp.custom_route("/login", methods=["GET", "POST"])(login_page)

@mcp.tool(
    description="List email with parameters "
    )
async def list_emails():
    ...

@mcp.tool(description="")
async def serach_emails():
    ...
@mcp.tool(description="")
async def read_email():
    ...

@mcp.tool(description="")
async def create_draft():
    ...
@mcp.tool(description="")
async def send_email():
    ...


def main():
    mcp.run(transport="http", host="127.0.0.1", port=8000)

if __name__ == "__main__":
    main()
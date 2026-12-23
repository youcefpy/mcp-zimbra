from datetime import date

from fastmcp import Context
from mcp.types import InputRequiredResult

from mcp_zimbra.common import _delete, _filters


async def delete_spams(
    ctx: Context,
    sender: str | None = None,
    text: str | None = None,
    on: date | None = None,
) -> dict | InputRequiredResult:
    """Move messages of the Junk folder to the Trash.
 
    Filter by exact sender address, words in the body and/or day. Without any
    filter, targets the whole Junk folder. The user confirms the list first.
    """
    return await _delete(ctx, "\\Junk", _filters(from_=sender, body=text, date=on))
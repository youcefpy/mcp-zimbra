from datetime import date

from fastmcp import Context
from mcp.types import InputRequiredResult

from mcp_zimbra.common import _delete, _filters


async def delete_drafts(
    ctx: Context,
    recipient: str | None = None,
    subject: str | None = None,
    on: date | None = None,
) -> dict | InputRequiredResult:
    """Move drafts to the Trash, by recipient, subject and/or day.
 
    Without any filter, targets all drafts. The user confirms the list first.
    """
    return await _delete(ctx, "\\Drafts", _filters(to=recipient, subject=subject, date=on))
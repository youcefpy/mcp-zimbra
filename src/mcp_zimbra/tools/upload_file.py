"""Need Review, Try to upload document when create draft """
import os

from mcp_zimbra.common import _get_credentials
from mcp_zimbra.uploads import upload_store


def create_upload_link() -> dict:
    """Create a one-time link where the user uploads a file to attach to a draft.

    Give the link to the user, wait until they say the upload is done,
    then call create_draft with attachment_id set to file_id.
    """
    email_address, _ = _get_credentials()
    file_id = upload_store.create(email_address)
    base_url = os.getenv("BASE_URL", "http://localhost:8000")
    return {"file_id": file_id, "upload_url": f"{base_url}/upload?ticket={file_id}"}
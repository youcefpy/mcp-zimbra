"""The address the server listens on, and the protection that goes with it."""
from unittest.mock import patch

import pytest

from mcp_zimbra import server, storage


@pytest.mark.parametrize("host, protection", [("127.0.0.1", None), ("0.0.0.0", True)])
def test_the_host_header_is_always_checked(monkeypatch, host, protection):
    monkeypatch.setattr(server, "SERVER_HOST", host)
    with patch.object(storage, "persist_from_env"), patch.object(server.mcp, "run") as run:
        server.main()
    assert run.call_args.kwargs["host"] == host
    # None: FastMCP protects loopback addresses by itself
    assert run.call_args.kwargs["host_origin_protection"] is protection

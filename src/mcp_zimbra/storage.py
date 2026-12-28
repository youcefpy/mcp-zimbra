"""Keep the OAuth sessions in a SQLite file, so that they survive a restart.

Each dictionary of the provider is replaced by a SqliteDict, which behaves like
a normal dictionary. The rest of the authentication code does not change.
"""
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, MutableMapping
from pathlib import Path
from typing import Any

from mcp.server.auth.provider import AccessToken, RefreshToken
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import BaseModel

from mcp_zimbra.crypto import decrypt, encrypt

# A session that is not refreshed for this long is deleted, password included
SESSION_MAX_AGE = 30 * 24 * 3600

PURGE_SECONDS = 3600

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL,
    payload TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (name, key_hash)
)
"""


class Database:
    """One SQLite connection, shared by all the dictionaries."""

    def __init__(self, path: str, clock: Callable[[], float] = time.time):
        if path != ":memory:":
            file = Path(path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch(mode=0o600)  # on Linux, only the owner can read the file
        self.clock = clock
        self.tables: list[SqliteDict] = []
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(
            path, check_same_thread=False, isolation_level=None
        )
        self.execute(SCHEMA)

    def execute(self, sql: str, *values: Any) -> list[tuple]:
        with self._lock:
            return self._connection.execute(sql, values).fetchall()

    def purge_every(self, seconds: float) -> None:
        """Delete the old sessions in the background, even if nobody signs in."""

        def purge() -> None:
            while not self._closed.wait(seconds):
                try:
                    for table in self.tables:
                        table.purge()
                except sqlite3.Error:
                    logger.exception("Old sessions not deleted: trying again later")

        threading.Thread(target=purge, name="purge", daemon=True).start()

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            self._connection.close()


class SqliteDict(MutableMapping[str, Any]):
    """A dictionary stored in SQLite, with hashed keys and encrypted values.

    The keys are tokens: they are only readable with ENCRYPTION_KEY.
    """

    def __init__(
        self,
        database: Database,
        name: str,
        dump: Callable[[Any], Any],
        load: Callable[[Any], Any],
        max_age: float | None = None,
    ):
        self._database = database
        self._name = name
        self._dump = dump
        self._load = load
        self._max_age = max_age
        self.purge()
        database.tables.append(self)

    @staticmethod
    def _hash(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    def _oldest(self) -> float:
        return self._database.clock() - self._max_age if self._max_age else 0

    def purge(self) -> None:
        self._database.execute(
            "DELETE FROM entries WHERE name = ? AND updated_at < ?",
            self._name,
            self._oldest(),
        )

    def _items(self) -> Iterator[tuple[str, Any]]:
        rows = self._database.execute(
            "SELECT payload FROM entries WHERE name = ? AND updated_at >= ?",
            self._name,
            self._oldest(),
        )
        for (payload,) in rows:
            try:
                key, value = json.loads(decrypt(payload))
            except ValueError:  # written with another ENCRYPTION_KEY
                continue
            yield key, self._load(value)

    def __getitem__(self, key: str) -> Any:
        rows = self._database.execute(
            "SELECT payload FROM entries"
            " WHERE name = ? AND key_hash = ? AND updated_at >= ?",
            self._name,
            self._hash(key),
            self._oldest(),
        )
        if not rows:
            raise KeyError("Unknown key")  # never put the token in an error
        try:
            _, value = json.loads(decrypt(rows[0][0]))
        except ValueError:  # written with another ENCRYPTION_KEY
            raise KeyError("Unreadable entry") from None
        return self._load(value)

    def __setitem__(self, key: str, value: Any) -> None:
        self.purge()
        self._database.execute(
            "INSERT OR REPLACE INTO entries VALUES (?, ?, ?, ?)",
            self._name,
            self._hash(key),
            encrypt(json.dumps([key, self._dump(value)])),
            self._database.clock(),
        )

    def __delitem__(self, key: str) -> None:
        deleted = self._database.execute(
            "DELETE FROM entries WHERE name = ? AND key_hash = ? RETURNING 1",
            self._name,
            self._hash(key),
        )
        if not deleted:
            raise KeyError("Unknown key")

    def __iter__(self) -> Iterator[str]:
        return iter([key for key, _ in self._items()])

    def __len__(self) -> int:
        return sum(1 for _ in self._items())


def _dump_model(value: BaseModel) -> dict[str, Any]:
    return value.model_dump(mode="json")


def _same(value: Any) -> Any:
    return value


def persist(provider: Any, path: str, clock: Callable[[], float] = time.time) -> Database:
    """Store the sessions of a ZimbraAuth provider in the SQLite file at path.

    Logins in progress (pending requests and codes) stay in memory: they only
    last a few minutes.
    """
    encrypt("check")  # fail at startup, not at the first login, without a key
    database = Database(path, clock)

    def table(name: str, dump: Callable, load: Callable) -> SqliteDict:
        return SqliteDict(database, name, dump, load, max_age=SESSION_MAX_AGE)

    # Clients have no maximum age: the assistant keeps using the same identifier
    provider.clients = SqliteDict(
        database, "clients", _dump_model, OAuthClientInformationFull.model_validate
    )
    provider.unused_clients = SqliteDict(database, "unused_clients", _same, _same)
    provider.accounts = table("accounts", list, tuple)
    provider.access_tokens = table(
        "access_tokens", _dump_model, AccessToken.model_validate
    )
    provider.refresh_tokens = table(
        "refresh_tokens", _dump_model, RefreshToken.model_validate
    )
    provider._access_to_refresh_map = table("access_to_refresh", _same, _same)
    provider._refresh_to_access_map = table("refresh_to_access", _same, _same)
    return database


def persist_from_env(provider: Any) -> Database | None:
    """Use the file named by DATABASE_PATH, or stay in memory without it."""
    path = os.getenv("DATABASE_PATH")
    if not path:
        return None
    database = persist(provider, path)
    database.purge_every(PURGE_SECONDS)
    return database

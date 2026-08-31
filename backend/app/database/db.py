"""SQLite connection management.

Deliberately plain ``sqlite3`` rather than an ORM: the schema is small, the
queries are hand-written anyway, and every dependency avoided is one less
thing that can break ``./setup.sh`` on a fresh Mac.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

SCHEMA_VERSION = 1
_SCHEMA_PATH = Path(__file__).with_name("schema.sql")

_local = threading.local()


def _configure(conn: sqlite3.Connection) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    # A classroom app has one writer; a short busy timeout is plenty and keeps
    # the WebSocket handler from ever seeing "database is locked".
    conn.execute("PRAGMA busy_timeout = 5000")


class Database:
    """A tiny connection factory with per-thread connections."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.path), check_same_thread=False, isolation_level=None
        )
        _configure(conn)
        return conn

    @property
    def _thread_conn(self) -> sqlite3.Connection:
        conn = getattr(_local, "conn", None)
        key = getattr(_local, "conn_path", None)
        if conn is None or key != str(self.path):
            conn = self.connect()
            _local.conn = conn
            _local.conn_path = str(self.path)
        return conn

    @contextmanager
    def cursor(self) -> Iterator[sqlite3.Cursor]:
        """A cursor on this thread's connection, wrapped in a transaction."""
        conn = self._thread_conn
        cur = conn.cursor()
        try:
            cur.execute("BEGIN")
            yield cur
            cur.execute("COMMIT")
        except Exception:
            try:
                cur.execute("ROLLBACK")
            except sqlite3.Error:  # pragma: no cover - rollback of a no-op tx
                pass
            raise
        finally:
            cur.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Cursor]:
        """A read-only cursor -- no transaction wrapper, so reads never block."""
        cur = self._thread_conn.cursor()
        try:
            yield cur
        finally:
            cur.close()

    def initialize(self) -> None:
        """Create the schema if absent.  Safe to call on every start-up."""
        sql = _SCHEMA_PATH.read_text(encoding="utf-8")
        conn = self._thread_conn
        conn.executescript(sql)
        cur = conn.execute("SELECT version FROM schema_version LIMIT 1")
        row = cur.fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,)
            )

    def close(self) -> None:
        conn = getattr(_local, "conn", None)
        if conn is not None:
            conn.close()
            _local.conn = None


_database: Optional[Database] = None


def init_database(path: Path | str) -> Database:
    global _database
    _database = Database(path)
    _database.initialize()
    return _database


def get_database() -> Database:
    if _database is None:  # pragma: no cover - guarded by app start-up
        raise RuntimeError("Database has not been initialised")
    return _database

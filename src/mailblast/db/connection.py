"""SQLite connection management, WAL initialization, and schema setup."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from mailblast.config.settings import get_db_path
from mailblast.core.categorizer import classify_email_category

SCHEMA_VERSION = 5
_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    """Lightweight SQLite database wrapper with WAL mode and foreign keys enabled."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA cache_size=-4000;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        return conn

    def shrink_memory(self) -> None:
        """Release SQLite page cache memory and passively checkpoint the WAL."""
        with self.session() as conn:
            conn.execute("PRAGMA shrink_memory;")
            conn.execute("PRAGMA wal_checkpoint(PASSIVE);")

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        schema_sql = _SCHEMA_PATH.read_text(encoding="utf-8")
        with self.session() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(schema_sql)
            # Safe column migrations for existing databases
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(messages)").fetchall()
            }
            for col_name in ("is_pinned", "is_starred", "is_flagged"):
                if col_name not in cols:
                    conn.execute(
                        f"ALTER TABLE messages ADD COLUMN {col_name} INTEGER NOT NULL DEFAULT 0"
                    )
            if "category" not in cols:
                conn.execute(
                    "ALTER TABLE messages ADD COLUMN category TEXT NOT NULL DEFAULT 'primary'"
                )
                # Backfill categories for existing cached messages
                existing_rows = conn.execute(
                    "SELECT id, sender, subject, body_text FROM messages"
                ).fetchall()
                for er in existing_rows:
                    cat = classify_email_category(
                        er["sender"] or "",
                        er["subject"] or "",
                        er["body_text"] or "",
                    )
                    conn.execute(
                        "UPDATE messages SET category = ? WHERE id = ?",
                        (cat, er["id"]),
                    )
            acc_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(accounts)").fetchall()
            }
            if "signature_html" not in acc_cols:
                conn.execute(
                    "ALTER TABLE accounts ADD COLUMN signature_html TEXT NOT NULL DEFAULT ''"
                )
            row = conn.execute(
                "SELECT version FROM schema_migrations WHERE version = ?",
                (SCHEMA_VERSION,),
            ).fetchone()
            if row is None:
                now = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, now),
                )

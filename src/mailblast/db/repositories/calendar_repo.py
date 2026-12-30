"""Repository for Calendar reminders/events and campaign schedule lookups."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from mailblast.db.connection import Database


@dataclass
class CalendarEvent:
    id: Optional[int]
    event_date: str  # YYYY-MM-DD
    event_time: str  # HH:MM or ''
    title: str
    notes: str = ""
    created_at: str = ""


class CalendarRepository:
    """CRUD operations for user calendar events and reminders."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def add_event(
        self,
        event_date: str,
        title: str,
        event_time: str = "",
        notes: str = "",
    ) -> CalendarEvent:
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            cur = conn.execute(
                """
                INSERT INTO calendar_events (event_date, event_time, title, notes, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (event_date, event_time.strip(), title.strip(), notes.strip(), now),
            )
            return CalendarEvent(
                id=int(cur.lastrowid),
                event_date=event_date,
                event_time=event_time.strip(),
                title=title.strip(),
                notes=notes.strip(),
                created_at=now,
            )

    def list_by_date(self, event_date: str) -> list[CalendarEvent]:
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM calendar_events
                WHERE event_date = ?
                ORDER BY event_time ASC, id ASC
                """,
                (event_date,),
            ).fetchall()
            return [
                CalendarEvent(
                    id=int(r["id"]),
                    event_date=r["event_date"],
                    event_time=r["event_time"] or "",
                    title=r["title"],
                    notes=r["notes"] or "",
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def list_dates_with_events(self) -> set[str]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT DISTINCT event_date FROM calendar_events"
            ).fetchall()
            return {str(r["event_date"]) for r in rows}

    def delete_event(self, event_id: int) -> None:
        with self.db.session() as conn:
            conn.execute("DELETE FROM calendar_events WHERE id = ?", (event_id,))

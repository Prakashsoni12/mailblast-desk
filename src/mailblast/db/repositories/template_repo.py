"""Repository for saved HTML email templates."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from mailblast.core.templating import extract_placeholders
from mailblast.db.connection import Database


@dataclass
class Template:
    id: Optional[int]
    name: str
    subject_tpl: str
    html_body: str
    placeholders: list[str] = field(default_factory=list)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class TemplateRepository:
    """CRUD operations for reusable HTML templates."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def _row_to_template(self, row) -> Template:
        return Template(
            id=row["id"],
            name=row["name"],
            subject_tpl=row["subject_tpl"],
            html_body=row["html_body"],
            placeholders=json.loads(row["placeholders"] or "[]"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_all(self) -> list[Template]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM templates ORDER BY updated_at DESC, id DESC"
            ).fetchall()
            return [self._row_to_template(r) for r in rows]

    def get_by_id(self, template_id: int) -> Template | None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT * FROM templates WHERE id = ?", (template_id,)
            ).fetchone()
            return self._row_to_template(row) if row else None

    def save(self, tpl: Template) -> Template:
        now = datetime.now(timezone.utc).isoformat()
        placeholders = extract_placeholders(tpl.subject_tpl, tpl.html_body)
        placeholders_json = json.dumps(placeholders)

        with self.db.session() as conn:
            if tpl.id is None:
                cur = conn.execute(
                    """
                    INSERT INTO templates (name, subject_tpl, html_body, placeholders, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tpl.name.strip(),
                        tpl.subject_tpl,
                        tpl.html_body,
                        placeholders_json,
                        now,
                        now,
                    ),
                )
                tpl.id = cur.lastrowid
                tpl.created_at = now
                tpl.updated_at = now
            else:
                conn.execute(
                    """
                    UPDATE templates
                    SET name = ?, subject_tpl = ?, html_body = ?, placeholders = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        tpl.name.strip(),
                        tpl.subject_tpl,
                        tpl.html_body,
                        placeholders_json,
                        now,
                        tpl.id,
                    ),
                )
                tpl.updated_at = now

        tpl.placeholders = placeholders
        return tpl

    def delete(self, template_id: int) -> None:
        with self.db.session() as conn:
            conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))

"""Repository for IMAP folders, cached messages, FTS5 search, and bounce/reply correlation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import getaddresses
from typing import Optional

from mailblast.core.bounce_parser import BounceInfo
from mailblast.db.connection import Database


@dataclass
class Folder:
    id: int
    account_id: int
    remote_name: str
    role: str
    last_uid: int
    uid_validity: Optional[int] = None


@dataclass
class MailMessage:
    id: int
    account_id: int
    folder_id: int
    uid: Optional[int]
    message_id: str
    in_reply_to: str
    subject: str
    sender: str
    recipients_to: str
    recipients_cc: str
    body_text: str
    body_html: str
    date_utc: str
    is_read: bool
    is_bounce: bool
    has_attachments: bool
    is_pinned: bool = False
    is_starred: bool = False
    is_flagged: bool = False
    folder_role: str = ""
    category: str = "primary"


@dataclass
class MessageSummary:
    """Lightweight message projection for list rendering without full body_html/body_text."""

    id: int
    account_id: int
    folder_id: int
    uid: Optional[int]
    subject: str
    sender: str
    recipients_to: str
    body_text: str
    body_html: str
    date_utc: str
    is_read: bool
    is_bounce: bool
    has_attachments: bool
    is_pinned: bool = False
    is_starred: bool = False
    is_flagged: bool = False
    folder_role: str = ""
    category: str = "primary"


@dataclass
class AttachmentItem:
    id: int
    message_id: int
    filename: str
    mime_type: str
    size_bytes: int
    local_path: str


def normalize_folder_role(remote_name: str) -> str:
    """Map provider-specific IMAP folder names to canonical MailBlast roles."""
    low = remote_name.strip().lower()
    if low == "inbox":
        return "inbox"
    if any(k in low for k in ("sent", "[gmail]/sent mail")):
        return "sent"
    if "draft" in low:
        return "drafts"
    if any(k in low for k in ("spam", "junk")):
        return "spam"
    if any(k in low for k in ("trash", "deleted", "bin")):
        return "trash"
    return "other"


class MessageRepository:
    """Manages cached IMAP folders, messages, FTS5 search, and campaign correlation."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert_folder(self, account_id: int, remote_name: str) -> Folder:
        role = normalize_folder_role(remote_name)
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT * FROM folders WHERE account_id = ? AND remote_name = ?",
                (account_id, remote_name),
            ).fetchone()
            if row:
                return Folder(
                    id=row["id"],
                    account_id=row["account_id"],
                    remote_name=row["remote_name"],
                    role=row["role"],
                    last_uid=row["last_uid"] or 0,
                    uid_validity=row["uid_validity"],
                )
            cur = conn.execute(
                """
                INSERT INTO folders (account_id, remote_name, role, last_uid)
                VALUES (?, ?, ?, 0)
                """,
                (account_id, remote_name, role),
            )
            return Folder(
                id=int(cur.lastrowid),
                account_id=account_id,
                remote_name=remote_name,
                role=role,
                last_uid=0,
                uid_validity=None,
            )

    def update_folder_last_uid(self, folder_id: int, last_uid: int) -> None:
        with self.db.session() as conn:
            conn.execute(
                "UPDATE folders SET last_uid = ? WHERE id = ?",
                (last_uid, folder_id),
            )

    def update_folder_uid_validity(self, folder_id: int, uid_validity: int) -> None:
        with self.db.session() as conn:
            conn.execute(
                "UPDATE folders SET uid_validity = ? WHERE id = ?",
                (uid_validity, folder_id),
            )

    def reset_folder_cache(self, folder_id: int, new_uid_validity: int) -> None:
        """Clear cached messages when IMAP UIDVALIDITY changes and reset last_uid."""
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE folder_id = ?",
                (folder_id,),
            ).fetchall()
            for r in rows:
                conn.execute(
                    """
                    INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                    VALUES ('delete', ?, ?, ?, ?, ?)
                    """,
                    (r["id"], r["subject"] or "", r["sender"] or "", r["recipients_to"] or "", r["body_text"] or ""),
                )
            conn.execute("DELETE FROM messages WHERE folder_id = ?", (folder_id,))
            conn.execute(
                "UPDATE folders SET last_uid = 0, uid_validity = ? WHERE id = ?",
                (new_uid_validity, folder_id),
            )

    def get_folder_min_uid(self, folder_id: int) -> int | None:
        """Return the smallest cached IMAP UID for a folder, or None if empty."""
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT MIN(uid) AS min_uid FROM messages WHERE folder_id = ? AND uid IS NOT NULL AND uid > 0",
                (folder_id,),
            ).fetchone()
            if row and row["min_uid"] is not None:
                return int(row["min_uid"])
            return None

    def get_folder_uids(self, folder_id: int) -> set[int]:
        """Return all cached IMAP UIDs for a folder."""
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT uid FROM messages WHERE folder_id = ? AND uid IS NOT NULL AND uid > 0",
                (folder_id,),
            ).fetchall()
            return {int(r["uid"]) for r in rows}

    def insert_message(
        self,
        account_id: int,
        folder_id: int,
        uid: int,
        message_id: str,
        in_reply_to: str,
        subject: str,
        sender: str,
        recipients_to: str,
        recipients_cc: str,
        body_text: str,
        body_html: str,
        date_utc: str,
        is_read: bool,
        is_bounce: bool,
        has_attachments: bool,
        category: str = "primary",
    ) -> int | None:
        """Insert a message if (folder_id, uid) is new, and index it in FTS5."""
        with self.db.session() as conn:
            existing = conn.execute(
                "SELECT id FROM messages WHERE folder_id = ? AND uid = ?",
                (folder_id, uid),
            ).fetchone()
            if existing:
                return None

            cur = conn.execute(
                """
                INSERT INTO messages (
                    account_id, folder_id, uid, message_id, in_reply_to,
                    subject, sender, recipients_to, recipients_cc,
                    body_text, body_html, date_utc, is_read, is_bounce, has_attachments, category
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    folder_id,
                    uid,
                    message_id,
                    in_reply_to,
                    subject,
                    sender,
                    recipients_to,
                    recipients_cc,
                    body_text,
                    body_html,
                    date_utc,
                    1 if is_read else 0,
                    1 if is_bounce else 0,
                    1 if has_attachments else 0,
                    category or "primary",
                ),
            )
            msg_row_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO messages_fts (rowid, subject, sender, recipients_to, body_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (msg_row_id, subject, sender, recipients_to, body_text),
            )
            return msg_row_id

    def update_message_body(
        self,
        folder_id: int,
        uid: int,
        body_text: str,
        body_html: str,
    ) -> int | None:
        """Update cached body_text and body_html for an already-synced IMAP message and return its row id."""
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE folder_id = ? AND uid = ?",
                (folder_id, uid),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                """
                INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                VALUES ('delete', ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    row["subject"] or "",
                    row["sender"] or "",
                    row["recipients_to"] or "",
                    row["body_text"] or "",
                ),
            )
            conn.execute(
                "UPDATE messages SET body_text = ?, body_html = ? WHERE id = ?",
                (body_text, body_html, row["id"]),
            )
            conn.execute(
                """
                INSERT INTO messages_fts (rowid, subject, sender, recipients_to, body_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    row["subject"] or "",
                    row["sender"] or "",
                    row["recipients_to"] or "",
                    body_text,
                ),
            )
            return int(row["id"])

    def save_attachments(
        self,
        message_id: int,
        items: list[tuple[str, str, int, str]],
    ) -> None:
        """Replace/store attachment metadata [(filename, mime_type, size_bytes, local_path), ...] for a message."""
        with self.db.session() as conn:
            conn.execute("DELETE FROM attachments WHERE message_id = ?", (message_id,))
            if items:
                conn.executemany(
                    """
                    INSERT INTO attachments (message_id, filename, mime_type, size_bytes, local_path)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [(message_id, fn, mt, sz, lp) for fn, mt, sz, lp in items],
                )

    def list_attachments(self, message_id: int) -> list[AttachmentItem]:
        """Return cached attachment records for a message."""
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM attachments WHERE message_id = ? ORDER BY id ASC",
                (message_id,),
            ).fetchall()
            return [
                AttachmentItem(
                    id=int(r["id"]),
                    message_id=int(r["message_id"]),
                    filename=str(r["filename"]),
                    mime_type=str(r["mime_type"] or ""),
                    size_bytes=int(r["size_bytes"] or 0),
                    local_path=str(r["local_path"] or ""),
                )
                for r in rows
            ]

    def get_folder_by_id(self, folder_id: int) -> Folder | None:
        with self.db.session() as conn:
            row = conn.execute("SELECT * FROM folders WHERE id = ?", (folder_id,)).fetchone()
            if not row:
                return None
            return Folder(
                id=row["id"],
                account_id=row["account_id"],
                remote_name=row["remote_name"],
                role=row["role"],
                last_uid=row["last_uid"] or 0,
                uid_validity=row["uid_validity"],
            )

    def save_local_draft(
        self,
        account_id: int,
        draft_id: int | None,
        to_addr: str,
        subject: str,
        body_text: str,
        in_reply_to: str = "",
        sender: str = "",
    ) -> int:
        """Create or update a local draft message in the account's 'drafts' folder."""
        folder = self.upsert_folder(account_id, "Drafts")
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            if draft_id is not None:
                existing = conn.execute(
                    "SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE id = ? AND uid IS NULL",
                    (draft_id,),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                        VALUES ('delete', ?, ?, ?, ?, ?)
                        """,
                        (
                            existing["id"],
                            existing["subject"] or "",
                            existing["sender"] or "",
                            existing["recipients_to"] or "",
                            existing["body_text"] or "",
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE messages
                        SET account_id = ?, folder_id = ?, in_reply_to = ?,
                            subject = ?, sender = ?, recipients_to = ?,
                            body_text = ?, date_utc = ?, is_read = 1
                        WHERE id = ?
                        """,
                        (
                            account_id,
                            folder.id,
                            in_reply_to,
                            subject or "(No Subject)",
                            sender,
                            to_addr,
                            body_text,
                            now_iso,
                            draft_id,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO messages_fts (rowid, subject, sender, recipients_to, body_text)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (draft_id, subject or "(No Subject)", sender, to_addr, body_text),
                    )
                    return draft_id

            cur = conn.execute(
                """
                INSERT INTO messages (
                    account_id, folder_id, uid, message_id, in_reply_to,
                    subject, sender, recipients_to, recipients_cc,
                    body_text, body_html, date_utc, is_read, is_bounce, has_attachments
                ) VALUES (?, ?, NULL, '', ?, ?, ?, ?, '', ?, '', ?, 1, 0, 0)
                """,
                (
                    account_id,
                    folder.id,
                    in_reply_to,
                    subject or "(No Subject)",
                    sender,
                    to_addr,
                    body_text,
                    now_iso,
                ),
            )
            msg_row_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO messages_fts (rowid, subject, sender, recipients_to, body_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (msg_row_id, subject or "(No Subject)", sender, to_addr, body_text),
            )
            return msg_row_id

    def delete_local_draft(self, draft_id: int) -> None:
        """Delete a local draft message if it has not been synced from IMAP (uid IS NULL)."""
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE id = ? AND uid IS NULL",
                (draft_id,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                    VALUES ('delete', ?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        row["subject"] or "",
                        row["sender"] or "",
                        row["recipients_to"] or "",
                        row["body_text"] or "",
                    ),
                )
                conn.execute("DELETE FROM messages WHERE id = ?", (draft_id,))

    def delete_messages(self, message_ids: list[int]) -> int:
        """Delete messages by ID from any folder (Inbox, Sent, Drafts, Undelivered, Spam)."""
        ids = [int(mid) for mid in message_ids if mid]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.db.session() as conn:
            rows = conn.execute(
                f"SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE id IN ({placeholders})",
                tuple(ids),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """
                    INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                    VALUES ('delete', ?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        row["subject"] or "",
                        row["sender"] or "",
                        row["recipients_to"] or "",
                        row["body_text"] or "",
                    ),
                )
            cur = conn.execute(
                f"DELETE FROM messages WHERE id IN ({placeholders})",
                tuple(ids),
            )
            return cur.rowcount

    def record_local_sent_message(
        self,
        account_id: int,
        message_id: str,
        in_reply_to: str,
        subject: str,
        sender: str,
        recipients_to: str,
        body_text: str,
        body_html: str,
        has_attachments: bool = False,
        campaign_id: int | None = None,
    ) -> int:
        """Store a local copy of an outgoing email in the account's 'sent' folder."""
        folder = self.upsert_folder(account_id, "Sent")
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (
                    account_id, folder_id, uid, message_id, in_reply_to,
                    subject, sender, recipients_to, recipients_cc,
                    body_text, body_html, date_utc, is_read, is_bounce,
                    has_attachments, campaign_id
                ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, '', ?, ?, ?, 1, 0, ?, ?)
                """,
                (
                    account_id,
                    folder.id,
                    message_id,
                    in_reply_to,
                    subject,
                    sender,
                    recipients_to,
                    body_text,
                    body_html,
                    now_iso,
                    1 if has_attachments else 0,
                    campaign_id,
                ),
            )
            msg_row_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO messages_fts (rowid, subject, sender, recipients_to, body_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (msg_row_id, subject, sender, recipients_to, body_text),
            )
            return msg_row_id

    def save_local_draft(
        self,
        account_id: int,
        draft_id: int | None,
        to_addr: str,
        subject: str,
        body_text: str,
        in_reply_to: str = "",
        sender: str = "",
    ) -> int:
        """Create or update a local draft message in the account's 'drafts' folder."""
        folder = self.upsert_folder(account_id, "Drafts")
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            if draft_id is not None:
                existing = conn.execute(
                    "SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE id = ? AND uid IS NULL",
                    (draft_id,),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                        VALUES ('delete', ?, ?, ?, ?, ?)
                        """,
                        (
                            existing["id"],
                            existing["subject"] or "",
                            existing["sender"] or "",
                            existing["recipients_to"] or "",
                            existing["body_text"] or "",
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE messages
                        SET account_id = ?, folder_id = ?, in_reply_to = ?,
                            subject = ?, sender = ?, recipients_to = ?,
                            body_text = ?, date_utc = ?, is_read = 1
                        WHERE id = ?
                        """,
                        (
                            account_id,
                            folder.id,
                            in_reply_to,
                            subject or "(No Subject)",
                            sender,
                            to_addr,
                            body_text,
                            now_iso,
                            draft_id,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO messages_fts (rowid, subject, sender, recipients_to, body_text)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (draft_id, subject or "(No Subject)", sender, to_addr, body_text),
                    )
                    return draft_id

            cur = conn.execute(
                """
                INSERT INTO messages (
                    account_id, folder_id, uid, message_id, in_reply_to,
                    subject, sender, recipients_to, recipients_cc,
                    body_text, body_html, date_utc, is_read, is_bounce, has_attachments
                ) VALUES (?, ?, NULL, '', ?, ?, ?, ?, '', ?, '', ?, 1, 0, 0)
                """,
                (
                    account_id,
                    folder.id,
                    in_reply_to,
                    subject or "(No Subject)",
                    sender,
                    to_addr,
                    body_text,
                    now_iso,
                ),
            )
            msg_row_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO messages_fts (rowid, subject, sender, recipients_to, body_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (msg_row_id, subject or "(No Subject)", sender, to_addr, body_text),
            )
            return msg_row_id

    def delete_local_draft(self, draft_id: int) -> None:
        """Delete a local draft message if it has not been synced from IMAP (uid IS NULL)."""
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE id = ? AND uid IS NULL",
                (draft_id,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                    VALUES ('delete', ?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        row["subject"] or "",
                        row["sender"] or "",
                        row["recipients_to"] or "",
                        row["body_text"] or "",
                    ),
                )
                conn.execute("DELETE FROM messages WHERE id = ?", (draft_id,))

    def delete_messages(self, message_ids: list[int]) -> int:
        """Delete messages by ID from any folder (Inbox, Sent, Drafts, Undelivered, Spam)."""
        ids = [int(mid) for mid in message_ids if mid]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.db.session() as conn:
            rows = conn.execute(
                f"SELECT id, subject, sender, recipients_to, body_text FROM messages WHERE id IN ({placeholders})",
                tuple(ids),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """
                    INSERT INTO messages_fts (messages_fts, rowid, subject, sender, recipients_to, body_text)
                    VALUES ('delete', ?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        row["subject"] or "",
                        row["sender"] or "",
                        row["recipients_to"] or "",
                        row["body_text"] or "",
                    ),
                )
            cur = conn.execute(
                f"DELETE FROM messages WHERE id IN ({placeholders})",
                tuple(ids),
            )
            return cur.rowcount

    def apply_bounce_correlation(self, bounce: BounceInfo) -> int:
        """Update campaign_recipients status to 'bounced' for a detected bounce."""
        if not bounce.is_bounce:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            if bounce.original_message_id:
                cur = conn.execute(
                    """
                    UPDATE campaign_recipients
                    SET status = 'bounced', bounce_reason = ?, bounced_at = ?
                    WHERE message_id_hdr = ? AND status IN ('sent', 'sending')
                    """,
                    (bounce.reason, now, bounce.original_message_id),
                )
                if cur.rowcount > 0:
                    return cur.rowcount
            if bounce.failed_address:
                cur = conn.execute(
                    """
                    UPDATE campaign_recipients
                    SET status = 'bounced', bounce_reason = ?, bounced_at = ?
                    WHERE LOWER(email) = ? AND status = 'sent'
                    """,
                    (bounce.reason, now, bounce.failed_address.lower()),
                )
                return cur.rowcount
        return 0

    def apply_reply_correlation(self, in_reply_to: str, sender_email: str) -> int:
        """Mark campaign_recipients as 'replied' when an incoming In-Reply-To matches."""
        if not in_reply_to and not sender_email:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            if in_reply_to:
                cur = conn.execute(
                    """
                    UPDATE campaign_recipients
                    SET status = 'replied', replied_at = ?
                    WHERE message_id_hdr = ? AND status IN ('sent', 'bounced')
                    """,
                    (now, in_reply_to.strip()),
                )
                if cur.rowcount > 0:
                    return cur.rowcount
        return 0

    def _row_to_msg(self, row) -> MailMessage:
        keys = row.keys()
        return MailMessage(
            id=row["id"],
            account_id=row["account_id"],
            folder_id=row["folder_id"],
            uid=row["uid"],
            message_id=row["message_id"] or "",
            in_reply_to=row["in_reply_to"] or "",
            subject=row["subject"] or "",
            sender=row["sender"] or "",
            recipients_to=row["recipients_to"] or "",
            recipients_cc=row["recipients_cc"] or "",
            body_text=row["body_text"] or "",
            body_html=row["body_html"] or "",
            date_utc=row["date_utc"],
            is_read=bool(row["is_read"]),
            is_bounce=bool(row["is_bounce"]),
            has_attachments=bool(row["has_attachments"]),
            is_pinned=bool(row["is_pinned"]) if "is_pinned" in keys else False,
            is_starred=bool(row["is_starred"]) if "is_starred" in keys else False,
            is_flagged=bool(row["is_flagged"]) if "is_flagged" in keys else False,
            folder_role=str(row["folder_role"] or "") if "folder_role" in keys else "",
            category=str(row["category"] or "primary") if "category" in keys else "primary",
        )

    @staticmethod
    def _build_message_filter(
        account_id: int | None = None,
        role: str = "inbox",
        search_query: str = "",
        category: str | None = None,
    ) -> tuple[str, list[object]]:
        params: list[object] = []
        where_clauses: list[str] = []

        if account_id is not None:
            where_clauses.append("m.account_id = ?")
            params.append(account_id)

        if role == "undelivered":
            where_clauses.append("m.is_bounce = 1")
        elif role == "starred":
            where_clauses.append("m.is_starred = 1")
        elif role == "flagged":
            where_clauses.append("m.is_flagged = 1")
        elif role == "all":
            pass
        else:
            where_clauses.append("f.role = ?")
            params.append(role)

        if category and category != "all":
            where_clauses.append("m.category = ?")
            params.append(category)

        if search_query.strip():
            # Quote tokens for safe FTS5 prefix search, skipping empty/punctuation-only tokens
            tokens = [t.replace('"', "").strip() for t in search_query.strip().split()]
            tokens = [t for t in tokens if t]
            if tokens:
                where_clauses.append(
                    "m.id IN (SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?)"
                )
                fts_expr = " ".join(f'"{t}"*' for t in tokens)
                params.append(fts_expr)

        where_sql = " AND ".join(where_clauses) if where_clauses else "1=1"
        return where_sql, params

    def list_message_summaries(
        self,
        account_id: int | None = None,
        role: str = "inbox",
        search_query: str = "",
        category: str | None = None,
        limit: int = 500,
    ) -> list[MessageSummary]:
        """List lightweight message summaries (truncated snippets only) to minimize RAM usage."""
        where_sql, params = self._build_message_filter(
            account_id=account_id,
            role=role,
            search_query=search_query,
            category=category,
        )
        params.append(limit)

        with self.db.session() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    m.id, m.account_id, m.folder_id, m.uid,
                    m.subject, m.sender, m.recipients_to,
                    SUBSTR(COALESCE(m.body_text, ''), 1, 220) AS snippet_text,
                    CASE
                        WHEN LENGTH(COALESCE(m.body_text, '')) = 0
                        THEN SUBSTR(COALESCE(m.body_html, ''), 1, 600)
                        ELSE ''
                    END AS snippet_html,
                    m.date_utc, m.is_read, m.is_bounce, m.has_attachments,
                    m.is_pinned, m.is_starred, m.is_flagged, m.category,
                    f.role AS folder_role
                FROM messages m
                JOIN folders f ON f.id = m.folder_id
                WHERE {where_sql}
                ORDER BY m.is_pinned DESC, m.date_utc DESC, m.id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            return [
                MessageSummary(
                    id=row["id"],
                    account_id=row["account_id"],
                    folder_id=row["folder_id"],
                    uid=row["uid"],
                    subject=row["subject"] or "",
                    sender=row["sender"] or "",
                    recipients_to=row["recipients_to"] or "",
                    body_text=row["snippet_text"] or "",
                    body_html=row["snippet_html"] or "",
                    date_utc=row["date_utc"],
                    is_read=bool(row["is_read"]),
                    is_bounce=bool(row["is_bounce"]),
                    has_attachments=bool(row["has_attachments"]),
                    is_pinned=bool(row["is_pinned"]),
                    is_starred=bool(row["is_starred"]),
                    is_flagged=bool(row["is_flagged"]),
                    folder_role=str(row["folder_role"] or ""),
                    category=str(row["category"] or "primary"),
                )
                for row in rows
            ]

    def list_messages(
        self,
        account_id: int | None = None,
        role: str = "inbox",
        search_query: str = "",
        category: str | None = None,
        limit: int = 2000,
    ) -> list[MailMessage]:
        """List cached messages by folder role (or 'starred', 'flagged', 'undelivered', 'all') and optional FTS5 query."""
        where_sql, params = self._build_message_filter(
            account_id=account_id,
            role=role,
            search_query=search_query,
            category=category,
        )
        params.append(limit)

        with self.db.session() as conn:
            rows = conn.execute(
                f"""
                SELECT m.*, f.role AS folder_role
                FROM messages m
                JOIN folders f ON f.id = m.folder_id
                WHERE {where_sql}
                ORDER BY m.is_pinned DESC, m.date_utc DESC, m.id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            return [self._row_to_msg(r) for r in rows]

    def get_message(self, message_id: int) -> MailMessage | None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT m.*, f.role AS folder_role FROM messages m LEFT JOIN folders f ON f.id = m.folder_id WHERE m.id = ?",
                (message_id,),
            ).fetchone()
            return self._row_to_msg(row) if row else None

    def mark_read(self, message_id: int) -> None:
        with self.db.session() as conn:
            conn.execute("UPDATE messages SET is_read = 1 WHERE id = ?", (message_id,))

    def toggle_read(self, message_id: int) -> bool:
        """Toggle is_read state for a message and return the new is_read boolean."""
        with self.db.session() as conn:
            row = conn.execute("SELECT is_read FROM messages WHERE id = ?", (message_id,)).fetchone()
            if not row:
                return True
            new_val = 0 if row["is_read"] else 1
            conn.execute("UPDATE messages SET is_read = ? WHERE id = ?", (new_val, message_id))
            return bool(new_val)

    def list_attachment_names_for_messages(
        self, message_ids: list[int]
    ) -> dict[int, list[str]]:
        """Batch-fetch attachment filenames keyed by message_id."""
        ids = [int(mid) for mid in message_ids if mid]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        result: dict[int, list[str]] = {}
        with self.db.session() as conn:
            rows = conn.execute(
                f"SELECT message_id, filename FROM attachments WHERE message_id IN ({placeholders}) ORDER BY id ASC",
                tuple(ids),
            ).fetchall()
            for r in rows:
                result.setdefault(int(r["message_id"]), []).append(str(r["filename"]))
        return result

    def toggle_message_marker(self, message_id: int, field: str) -> bool:
        """Toggle is_pinned, is_starred, or is_flagged for a message and return the new state."""
        if field not in ("is_pinned", "is_starred", "is_flagged"):
            raise ValueError(f"Unsupported marker field: {field}")
        with self.db.session() as conn:
            row = conn.execute(
                f"SELECT {field} FROM messages WHERE id = ?",
                (message_id,),
            ).fetchone()
            if not row:
                return False
            new_val = 0 if row[field] else 1
            conn.execute(
                f"UPDATE messages SET {field} = ? WHERE id = ?",
                (new_val, message_id),
            )
            return bool(new_val)

    def get_unread_category_counts(self, account_id: int | None = None) -> dict[str, int]:
        """Return unread message counts grouped by Inbox category."""
        params: list[object] = []
        acc_clause = ""
        if account_id is not None:
            acc_clause = "AND m.account_id = ?"
            params.append(account_id)
        with self.db.session() as conn:
            rows = conn.execute(
                f"""
                SELECT m.category, COUNT(*) AS cnt
                FROM messages m
                JOIN folders f ON f.id = m.folder_id
                WHERE f.role = 'inbox' AND m.is_read = 0 {acc_clause}
                GROUP BY m.category
                """,
                tuple(params),
            ).fetchall()
            return {str(r["category"] or "primary"): int(r["cnt"]) for r in rows}

    def list_known_emails(self, limit: int = 1000) -> list[str]:
        """Return deduplicated email suggestions from messages, campaign_recipients, and accounts."""
        by_addr: dict[str, str] = {}

        def _record(name: str, addr: str) -> None:
            clean_addr = (addr or "").strip()
            if "@" not in clean_addr:
                return
            key = clean_addr.lower()
            clean_name = " ".join((name or "").strip().split())
            if clean_name and clean_name.lower() != key:
                formatted = f"{clean_name} <{clean_addr}>"
            else:
                formatted = clean_addr
            existing = by_addr.get(key)
            if existing is None or (len(formatted) > len(existing) and "<" in formatted):
                by_addr[key] = formatted

        with self.db.session() as conn:
            for r in conn.execute(
                "SELECT email, name FROM campaign_recipients WHERE email IS NOT NULL AND email != '' ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall():
                _record(str(r["name"] or ""), str(r["email"] or ""))

            for r in conn.execute(
                "SELECT sender, recipients_to, recipients_cc FROM messages ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall():
                raw_fields = [
                    str(r["sender"] or ""),
                    str(r["recipients_to"] or ""),
                    str(r["recipients_cc"] or ""),
                ]
                for name, addr in getaddresses(raw_fields):
                    _record(name, addr)

            for r in conn.execute(
                "SELECT display_name, email FROM accounts WHERE email IS NOT NULL AND email != ''"
            ).fetchall():
                _record(str(r["display_name"] or ""), str(r["email"] or ""))

        return sorted(by_addr.values(), key=lambda s: s.lower())[:limit]

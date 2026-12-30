"""Repository for managing mail accounts and daily send quotas."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Optional

from mailblast.core.security import delete_account_secret, save_account_secret
from mailblast.db.connection import Database


@dataclass
class Account:
    id: Optional[int]
    label: str
    display_name: str
    email: str
    username: str
    provider_preset: str
    smtp_host: str
    smtp_port: int
    smtp_security: str
    imap_host: str
    imap_port: int
    imap_security: str
    auth_type: str = "password"
    daily_limit: int = 400
    sent_today: int = 0
    quota_reset_date: Optional[str] = None
    is_default: bool = False
    signature_html: str = ""
    created_at: Optional[str] = None

    @property
    def remaining_today(self) -> int:
        today = date.today().isoformat()
        used = self.sent_today if self.quota_reset_date == today else 0
        return max(0, self.daily_limit - used)


class AccountRepository:
    """CRUD operations for mail accounts."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def _row_to_account(self, row) -> Account:
        return Account(
            id=row["id"],
            label=row["label"],
            display_name=row["display_name"],
            email=row["email"],
            username=row["username"],
            provider_preset=row["provider_preset"],
            smtp_host=row["smtp_host"],
            smtp_port=row["smtp_port"],
            smtp_security=row["smtp_security"],
            imap_host=row["imap_host"],
            imap_port=row["imap_port"],
            imap_security=row["imap_security"],
            auth_type=row["auth_type"],
            daily_limit=row["daily_limit"],
            sent_today=row["sent_today"],
            quota_reset_date=row["quota_reset_date"],
            is_default=bool(row["is_default"]),
            signature_html=str(row["signature_html"] or "") if "signature_html" in row.keys() else "",
            created_at=row["created_at"],
        )

    def list_all(self) -> list[Account]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM accounts ORDER BY is_default DESC, id ASC"
            ).fetchall()
            return [self._row_to_account(r) for r in rows]

    def get_by_id(self, account_id: int) -> Account | None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
            return self._row_to_account(row) if row else None

    def save(self, account: Account, secret: str | None = None) -> Account:
        now = datetime.now(timezone.utc).isoformat()
        today = date.today().isoformat()

        with self.db.session() as conn:
            if account.is_default:
                conn.execute("UPDATE accounts SET is_default = 0")

            if account.id is None:
                # Make first account default automatically
                count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
                is_default = 1 if (account.is_default or count == 0) else 0
                cur = conn.execute(
                    """
                    INSERT INTO accounts (
                        label, display_name, email, username, provider_preset,
                        smtp_host, smtp_port, smtp_security,
                        imap_host, imap_port, imap_security,
                        auth_type, daily_limit, sent_today, quota_reset_date,
                        is_default, signature_html, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                    """,
                    (
                        account.label,
                        account.display_name,
                        account.email.strip().lower(),
                        account.username.strip(),
                        account.provider_preset,
                        account.smtp_host.strip(),
                        account.smtp_port,
                        account.smtp_security,
                        account.imap_host.strip(),
                        account.imap_port,
                        account.imap_security,
                        account.auth_type,
                        account.daily_limit,
                        today,
                        is_default,
                        account.signature_html,
                        now,
                    ),
                )
                account.id = cur.lastrowid
                account.is_default = bool(is_default)
                account.created_at = now
            else:
                conn.execute(
                    """
                    UPDATE accounts SET
                        label = ?, display_name = ?, email = ?, username = ?,
                        provider_preset = ?, smtp_host = ?, smtp_port = ?, smtp_security = ?,
                        imap_host = ?, imap_port = ?, imap_security = ?,
                        auth_type = ?, daily_limit = ?, is_default = ?, signature_html = ?
                    WHERE id = ?
                    """,
                    (
                        account.label,
                        account.display_name,
                        account.email.strip().lower(),
                        account.username.strip(),
                        account.provider_preset,
                        account.smtp_host.strip(),
                        account.smtp_port,
                        account.smtp_security,
                        account.imap_host.strip(),
                        account.imap_port,
                        account.imap_security,
                        account.auth_type,
                        account.daily_limit,
                        1 if account.is_default else 0,
                        account.signature_html,
                        account.id,
                    ),
                )

        if secret is not None and secret != "" and account.id is not None:
            save_account_secret(account.id, secret)

        return account

    def update_signature(self, account_id: int, signature_html: str) -> None:
        """Persist the HTML email signature for an account."""
        with self.db.session() as conn:
            conn.execute(
                "UPDATE accounts SET signature_html = ? WHERE id = ?",
                (signature_html, account_id),
            )

    def delete(self, account_id: int) -> None:
        with self.db.session() as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        delete_account_secret(account_id)

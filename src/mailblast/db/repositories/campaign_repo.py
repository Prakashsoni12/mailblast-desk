"""Repository for campaigns, persistent recipient queues, and unsubscribe list."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Optional

from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database


@dataclass
class Campaign:
    id: Optional[int]
    account_id: int
    template_id: Optional[int]
    name: str
    subject_tpl: str
    html_body: str
    status: str = "draft"
    scheduled_at: Optional[str] = None
    delay_min_sec: int = 5
    delay_max_sec: int = 15
    common_attachments: list[str] = field(default_factory=list)
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


@dataclass
class CampaignRecipient:
    id: int
    campaign_id: int
    email: str
    name: str
    custom_fields: dict[str, str]
    attachment_path: str
    status: str
    message_id_hdr: Optional[str] = None
    error_message: Optional[str] = None
    bounce_reason: Optional[str] = None
    sent_at: Optional[str] = None
    bounced_at: Optional[str] = None
    replied_at: Optional[str] = None
    retry_count: int = 0


@dataclass
class CampaignStats:
    total: int = 0
    queued: int = 0
    sending: int = 0
    sent: int = 0
    failed: int = 0
    bounced: int = 0
    replied: int = 0
    skipped_unsubscribed: int = 0


class CampaignRepository:
    """Manages campaigns and crash-safe recipient queues in SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def _row_to_campaign(self, row) -> Campaign:
        return Campaign(
            id=row["id"],
            account_id=row["account_id"],
            template_id=row["template_id"],
            name=row["name"],
            subject_tpl=row["subject_tpl"],
            html_body=row["html_body"],
            status=row["status"],
            scheduled_at=row["scheduled_at"],
            delay_min_sec=row["delay_min_sec"],
            delay_max_sec=row["delay_max_sec"],
            common_attachments=json.loads(row["common_attachments"] or "[]"),
            created_at=row["created_at"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
        )

    def _row_to_recipient(self, row) -> CampaignRecipient:
        return CampaignRecipient(
            id=row["id"],
            campaign_id=row["campaign_id"],
            email=row["email"],
            name=row["name"] or "",
            custom_fields=json.loads(row["custom_fields"] or "{}"),
            attachment_path=row["attachment_path"] or "",
            status=row["status"],
            message_id_hdr=row["message_id_hdr"],
            error_message=row["error_message"],
            bounce_reason=row["bounce_reason"],
            sent_at=row["sent_at"],
            bounced_at=row["bounced_at"],
            replied_at=row["replied_at"],
            retry_count=row["retry_count"],
        )

    def create_campaign(
        self, campaign: Campaign, recipients: list[ValidatedRecipient]
    ) -> Campaign:
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            cur = conn.execute(
                """
                INSERT INTO campaigns (
                    account_id, template_id, name, subject_tpl, html_body,
                    status, scheduled_at, delay_min_sec, delay_max_sec,
                    common_attachments, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    campaign.account_id,
                    campaign.template_id,
                    campaign.name.strip(),
                    campaign.subject_tpl,
                    campaign.html_body,
                    campaign.status,
                    campaign.scheduled_at,
                    campaign.delay_min_sec,
                    campaign.delay_max_sec,
                    json.dumps(campaign.common_attachments),
                    now,
                ),
            )
            campaign.id = cur.lastrowid
            campaign.created_at = now

            conn.executemany(
                """
                INSERT INTO campaign_recipients (
                    campaign_id, email, name, custom_fields, attachment_path, status
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        campaign.id,
                        r.email,
                        r.name,
                        json.dumps(r.custom_fields),
                        r.attachment_path,
                        r.status,
                    )
                    for r in recipients
                ],
            )
        return campaign

    def save_draft_campaign(self, campaign: Campaign) -> Campaign:
        """Create or update an auto-saved draft campaign without recipients."""
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            if campaign.id is not None:
                cur = conn.execute(
                    """
                    UPDATE campaigns
                    SET account_id = ?, template_id = ?, name = ?,
                        subject_tpl = ?, html_body = ?, delay_min_sec = ?,
                        delay_max_sec = ?, common_attachments = ?
                    WHERE id = ? AND status = 'draft'
                    """,
                    (
                        campaign.account_id,
                        campaign.template_id,
                        campaign.name.strip() or "Untitled Draft",
                        campaign.subject_tpl,
                        campaign.html_body,
                        campaign.delay_min_sec,
                        campaign.delay_max_sec,
                        json.dumps(campaign.common_attachments),
                        campaign.id,
                    ),
                )
                if cur.rowcount > 0:
                    return campaign

            cur = conn.execute(
                """
                INSERT INTO campaigns (
                    account_id, template_id, name, subject_tpl, html_body,
                    status, scheduled_at, delay_min_sec, delay_max_sec,
                    common_attachments, created_at
                ) VALUES (?, ?, ?, ?, ?, 'draft', NULL, ?, ?, ?, ?)
                """,
                (
                    campaign.account_id,
                    campaign.template_id,
                    campaign.name.strip() or "Untitled Draft",
                    campaign.subject_tpl,
                    campaign.html_body,
                    campaign.delay_min_sec,
                    campaign.delay_max_sec,
                    json.dumps(campaign.common_attachments),
                    now,
                ),
            )
            campaign.id = int(cur.lastrowid)
            campaign.status = "draft"
            campaign.created_at = now
        return campaign

    def launch_draft_campaign(
        self, campaign: Campaign, recipients: list[ValidatedRecipient]
    ) -> Campaign:
        """Promote an existing draft campaign to queued/scheduled and attach recipients."""
        if campaign.id is None:
            return self.create_campaign(campaign, recipients)
        with self.db.session() as conn:
            cur = conn.execute(
                """
                UPDATE campaigns
                SET account_id = ?, template_id = ?, name = ?,
                    subject_tpl = ?, html_body = ?, status = ?,
                    scheduled_at = ?, delay_min_sec = ?, delay_max_sec = ?,
                    common_attachments = ?
                WHERE id = ? AND status = 'draft'
                """,
                (
                    campaign.account_id,
                    campaign.template_id,
                    campaign.name.strip(),
                    campaign.subject_tpl,
                    campaign.html_body,
                    campaign.status,
                    campaign.scheduled_at,
                    campaign.delay_min_sec,
                    campaign.delay_max_sec,
                    json.dumps(campaign.common_attachments),
                    campaign.id,
                ),
            )
            if cur.rowcount == 0:
                return self.create_campaign(campaign, recipients)
            conn.execute(
                "DELETE FROM campaign_recipients WHERE campaign_id = ?",
                (campaign.id,),
            )
            conn.executemany(
                """
                INSERT INTO campaign_recipients (
                    campaign_id, email, name, custom_fields, attachment_path, status
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        campaign.id,
                        r.email,
                        r.name,
                        json.dumps(r.custom_fields),
                        r.attachment_path,
                        r.status,
                    )
                    for r in recipients
                ],
            )
        return campaign

    def create_resend_campaign(
        self,
        source_campaign_id: int,
        recipient_ids: list[int] | None = None,
    ) -> Campaign | None:
        """Clone a campaign (all recipients or selected recipient_ids) as a new queued resend."""
        src = self.get_campaign(source_campaign_id)
        if src is None or src.status == "draft":
            return None

        src_recipients = self.list_recipients(source_campaign_id)
        if recipient_ids is not None:
            id_set = set(recipient_ids)
            selected = [r for r in src_recipients if r.id in id_set]
        else:
            selected = src_recipients

        if not selected:
            return None

        unsub = self.get_unsubscribed_emails()
        validated: list[ValidatedRecipient] = []
        for r in selected:
            is_unsub = r.email.strip().lower() in unsub
            validated.append(
                ValidatedRecipient(
                    email=r.email,
                    name=r.name,
                    custom_fields=dict(r.custom_fields),
                    attachment_path=r.attachment_path,
                    status="skipped_unsubscribed" if (recipient_ids is None and is_unsub) else "queued",
                )
            )

        if not any(v.status == "queued" for v in validated):
            return None

        base_name = src.name.removesuffix(" (Resend)").strip() or "Campaign"
        new_camp = Campaign(
            id=None,
            account_id=src.account_id,
            template_id=src.template_id,
            name=f"{base_name} (Resend)",
            subject_tpl=src.subject_tpl,
            html_body=src.html_body,
            status="queued",
            delay_min_sec=src.delay_min_sec,
            delay_max_sec=src.delay_max_sec,
            common_attachments=list(src.common_attachments),
        )
        return self.create_campaign(new_camp, validated)

    def delete_campaign(self, campaign_id: int) -> None:
        """Delete a campaign and its cascaded recipients and send logs."""
        with self.db.session() as conn:
            conn.execute("DELETE FROM campaigns WHERE id = ?", (campaign_id,))

    def list_campaigns(self) -> list[Campaign]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM campaigns ORDER BY id DESC"
            ).fetchall()
            return [self._row_to_campaign(r) for r in rows]

    def get_campaign(self, campaign_id: int) -> Campaign | None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT * FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone()
            return self._row_to_campaign(row) if row else None

    def get_stats(self, campaign_id: int) -> CampaignStats:
        stats = CampaignStats()
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT status, COUNT(*) as cnt
                FROM campaign_recipients
                WHERE campaign_id = ?
                GROUP BY status
                """,
                (campaign_id,),
            ).fetchall()
            for r in rows:
                cnt = int(r["cnt"])
                stats.total += cnt
                st = r["status"]
                if hasattr(stats, st):
                    setattr(stats, st, cnt)
        return stats

    def list_recipients(self, campaign_id: int) -> list[CampaignRecipient]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM campaign_recipients WHERE campaign_id = ? ORDER BY id ASC",
                (campaign_id,),
            ).fetchall()
            return [self._row_to_recipient(r) for r in rows]

    def set_campaign_status(
        self,
        campaign_id: int,
        status: str,
        started: bool = False,
        completed: bool = False,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            if started:
                conn.execute(
                    "UPDATE campaigns SET status = ?, started_at = COALESCE(started_at, ?) WHERE id = ?",
                    (status, now, campaign_id),
                )
            elif completed:
                conn.execute(
                    "UPDATE campaigns SET status = ?, completed_at = ? WHERE id = ?",
                    (status, now, campaign_id),
                )
            else:
                conn.execute(
                    "UPDATE campaigns SET status = ? WHERE id = ?",
                    (status, campaign_id),
                )

    def recover_in_flight_sending(self) -> int:
        """Reset any recipients left in 'sending' after a crash back to 'queued'."""
        with self.db.session() as conn:
            cur = conn.execute(
                "UPDATE campaign_recipients SET status = 'queued' WHERE status = 'sending'"
            )
            return cur.rowcount

    def claim_next_queued(self, campaign_id: int) -> CampaignRecipient | None:
        """Atomically claim the next queued recipient and mark it 'sending'."""
        with self.db.session() as conn:
            row = conn.execute(
                """
                SELECT * FROM campaign_recipients
                WHERE campaign_id = ? AND status = 'queued'
                ORDER BY id ASC LIMIT 1
                """,
                (campaign_id,),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE campaign_recipients SET status = 'sending' WHERE id = ?",
                (row["id"],),
            )
            rec = self._row_to_recipient(row)
            rec.status = "sending"
            return rec

    def mark_sent(self, recipient_id: int, account_id: int, message_id_hdr: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        today = date.today().isoformat()
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE campaign_recipients
                SET status = 'sent', message_id_hdr = ?, sent_at = ?, error_message = NULL
                WHERE id = ?
                """,
                (message_id_hdr, now, recipient_id),
            )
            conn.execute(
                """
                UPDATE accounts
                SET sent_today = CASE
                        WHEN quota_reset_date = ? THEN sent_today + 1
                        ELSE 1
                    END,
                    quota_reset_date = ?
                WHERE id = ?
                """,
                (today, today, account_id),
            )

    def mark_failed(self, recipient_id: int, error_message: str) -> None:
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE campaign_recipients
                SET status = 'failed', error_message = ?, retry_count = retry_count + 1
                WHERE id = ?
                """,
                (error_message[:500], recipient_id),
            )

    def requeue_failed(self, campaign_id: int) -> int:
        """Reset all 'failed' recipients in a campaign back to 'queued'."""
        with self.db.session() as conn:
            cur = conn.execute(
                """
                UPDATE campaign_recipients
                SET status = 'queued', error_message = NULL
                WHERE campaign_id = ? AND status = 'failed'
                """,
                (campaign_id,),
            )
            return cur.rowcount

    def get_unsubscribed_emails(self) -> set[str]:
        with self.db.session() as conn:
            rows = conn.execute("SELECT email FROM unsubscribe_list").fetchall()
            return {str(r["email"]).strip().lower() for r in rows}

    def list_unsubscribed(self) -> list[tuple[int, str, str, str]]:
        """Return [(id, email, reason, created_at), ...] sorted newest first."""
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT id, email, COALESCE(reason, '') AS reason, created_at "
                "FROM unsubscribe_list ORDER BY id DESC"
            ).fetchall()
            return [(int(r["id"]), r["email"], r["reason"], r["created_at"]) for r in rows]

    def add_unsubscribed(
        self, email: str, reason: str = "Manual", source_campaign_id: int | None = None
    ) -> None:
        norm = email.strip().lower()
        if not norm:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO unsubscribe_list (email, reason, source_campaign_id, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (norm, reason, source_campaign_id, now),
            )

    def remove_unsubscribed(self, email: str) -> None:
        with self.db.session() as conn:
            conn.execute(
                "DELETE FROM unsubscribe_list WHERE LOWER(email) = ?",
                (email.strip().lower(),),
            )

    def suppress_bounced_from_campaign(self, campaign_id: int) -> int:
        """Add all bounced recipients from a campaign to the global unsubscribe list."""
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT email, COALESCE(bounce_reason, 'Bounced') AS reason "
                "FROM campaign_recipients WHERE campaign_id = ? AND status = 'bounced'",
                (campaign_id,),
            ).fetchall()
            added = 0
            for r in rows:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO unsubscribe_list (email, reason, source_campaign_id, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (str(r["email"]).strip().lower(), r["reason"], campaign_id, now),
                )
                added += cur.rowcount
            return added

    def list_due_scheduled_campaigns(self, now_utc_iso: str | None = None) -> list[Campaign]:
        """Return scheduled campaigns whose scheduled_at <= current UTC time."""
        cutoff = now_utc_iso or datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM campaigns
                WHERE status = 'scheduled' AND scheduled_at IS NOT NULL AND scheduled_at <= ?
                ORDER BY scheduled_at ASC
                """,
                (cutoff,),
            ).fetchall()
            return [self._row_to_campaign(r) for r in rows]

    def add_send_log(
        self,
        campaign_id: int,
        event: str,
        detail: str,
        email: str = "",
        recipient_id: int | None = None,
        smtp_code: int | None = None,
    ) -> None:
        """Persist a granular SMTP/DNS/delivery diagnostic event for a campaign."""
        now = datetime.now(timezone.utc).isoformat()
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO send_logs (campaign_id, recipient_id, email, event, smtp_code, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (campaign_id, recipient_id, email, event, smtp_code, detail[:1000], now),
            )

    def list_send_logs(self, campaign_id: int, limit: int = 300) -> list[dict]:
        """Return diagnostic log entries for a campaign, newest first."""
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT id, campaign_id, recipient_id, email, event, smtp_code, detail, created_at
                FROM send_logs
                WHERE campaign_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (campaign_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

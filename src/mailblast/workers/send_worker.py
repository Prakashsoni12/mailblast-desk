"""Throttled, pause/resume-capable bulk SMTP sending worker."""

from __future__ import annotations

import base64
import mimetypes
import random
import re
import smtplib
import ssl
import time
import uuid
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from mailblast.core.dns_check import check_domain_deliverability
from mailblast.core.security import get_account_secret
from mailblast.core.templating import html_to_plain_text, render_template_string
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.db.repositories.message_repo import MessageRepository


_DATA_IMAGE_RE = re.compile(
    r"""src=(['"])data:image/([a-zA-Z0-9+.-]+);base64,([A-Za-z0-9+/=\s]+)\1""",
    re.IGNORECASE,
)


def _extract_inline_data_images(
    html_body: str, domain: str
) -> tuple[str, list[tuple[bytes, str, str, str]]]:
    """Replace embedded data:image/...;base64 URLs with cid: references for email clients."""
    inline_images: list[tuple[bytes, str, str, str]] = []
    seen_cids: dict[str, str] = {}

    def _replace(match: re.Match[str]) -> str:
        quote = match.group(1)
        raw_subtype = match.group(2).lower().split("+")[0]
        subtype = "jpeg" if raw_subtype == "jpg" else raw_subtype
        b64_payload = "".join(match.group(3).split())
        cache_key = f"{subtype}:{b64_payload}"
        if cache_key in seen_cids:
            return f"src={quote}cid:{seen_cids[cache_key]}{quote}"
        try:
            img_bytes = base64.b64decode(b64_payload, validate=True)
        except Exception:
            return match.group(0)

        idx = len(inline_images) + 1
        cid_value = f"inline_{idx}_{uuid.uuid4().hex[:8]}@{domain}"
        ext = "jpg" if subtype == "jpeg" else subtype
        filename = f"inline_{idx}.{ext}"
        seen_cids[cache_key] = cid_value
        inline_images.append((img_bytes, subtype, cid_value, filename))
        return f"src={quote}cid:{cid_value}{quote}"

    processed_html = _DATA_IMAGE_RE.sub(_replace, html_body)
    return processed_html, inline_images


def build_personalized_message(
    account: Account,
    campaign: Campaign,
    recipient_email: str,
    recipient_name: str,
    custom_fields: dict[str, str],
    per_recipient_attachment: str = "",
    message_id_hdr: str | None = None,
) -> tuple[EmailMessage, str]:
    """Construct an individual multipart/alternative EmailMessage with attachments."""
    ctx = dict(custom_fields)
    if "Name" not in ctx:
        ctx["Name"] = recipient_name
    if "Email" not in ctx:
        ctx["Email"] = recipient_email

    subject = render_template_string(campaign.subject_tpl, ctx)
    html_body = render_template_string(campaign.html_body, ctx)
    text_body = html_to_plain_text(html_body)

    sender_domain = account.email.split("@")[-1] if "@" in account.email else "localhost"
    msg_id = message_id_hdr or make_msgid(idstring=uuid.uuid4().hex[:12], domain=sender_domain)

    processed_html, inline_images = _extract_inline_data_images(html_body, sender_domain)

    msg = EmailMessage()
    msg["From"] = formataddr((account.display_name, account.email))
    msg["To"] = formataddr((recipient_name, recipient_email)) if recipient_name else recipient_email
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = msg_id

    msg.set_content(text_body or " ")
    msg.add_alternative(processed_html, subtype="html")
    if inline_images:
        html_part = msg.get_payload(1)
        for img_bytes, subtype, cid_value, filename in inline_images:
            html_part.add_related(
                img_bytes,
                maintype="image",
                subtype=subtype,
                cid=f"<{cid_value}>",
                filename=filename,
                disposition="inline",
            )

    all_attachments = list(campaign.common_attachments)
    if per_recipient_attachment:
        all_attachments.append(per_recipient_attachment)

    for att_str in all_attachments:
        att_path = Path(att_str)
        if not att_path.is_file():
            raise FileNotFoundError(f"Attachment not found: {att_path}")
        ctype, _ = mimetypes.guess_type(str(att_path))
        if ctype is None:
            maintype, subtype = "application", "octet-stream"
        else:
            maintype, subtype = ctype.split("/", 1)
        msg.add_attachment(
            att_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=att_path.name,
        )

    return msg, msg_id


class SendWorker(QThread):
    """Background worker that sends a campaign one recipient at a time with throttling."""

    progress_updated = Signal(int)  # campaign_id
    recipient_processed = Signal(int, str, str)  # (campaign_id, email, status)
    campaign_finished = Signal(int, str, str)  # (campaign_id, final_status, summary)

    def __init__(self, db: Database, campaign_id: int, parent=None) -> None:
        super().__init__(parent)
        self.db = db
        self.campaign_id = campaign_id
        self._pause_requested = False
        self._cancel_requested = False

    def request_pause(self) -> None:
        self._pause_requested = True

    def request_cancel(self) -> None:
        self._cancel_requested = True

    def _open_smtp(self, account: Account, password: str) -> smtplib.SMTP:
        context = ssl.create_default_context()
        if account.smtp_security == "SSL":
            server = smtplib.SMTP_SSL(
                account.smtp_host, account.smtp_port, timeout=20, context=context
            )
            server.ehlo()
        else:
            server = smtplib.SMTP(account.smtp_host, account.smtp_port, timeout=20)
            server.ehlo()
            if account.smtp_security == "STARTTLS":
                server.starttls(context=context)
                server.ehlo()
        server.login(account.username, password)
        return server

    @staticmethod
    def _send_and_capture_response(
        smtp_conn: smtplib.SMTP,
        from_addr: str,
        to_addr: str,
        msg: EmailMessage,
    ) -> tuple[int, str]:
        """Send one message over SMTP and return the exact (code, server_reply) from DATA."""
        code, resp = smtp_conn.mail(from_addr)
        if code != 250:
            raise smtplib.SMTPResponseException(code, resp)
        code, resp = smtp_conn.rcpt(to_addr)
        if code not in (250, 251):
            raise smtplib.SMTPRecipientsRefused({to_addr: (code, resp)})
        code, resp = smtp_conn.data(msg.as_bytes())
        if code != 250:
            raise smtplib.SMTPDataError(code, resp)
        text = resp.decode("utf-8", errors="replace") if isinstance(resp, bytes) else str(resp)
        return code, text

    def run(self) -> None:
        acc_repo = AccountRepository(self.db)
        camp_repo = CampaignRepository(self.db)
        msg_repo = MessageRepository(self.db)

        campaign = camp_repo.get_campaign(self.campaign_id)
        if not campaign:
            self.campaign_finished.emit(self.campaign_id, "failed", "Campaign not found.")
            return

        account = acc_repo.get_by_id(campaign.account_id)
        if not account:
            self.campaign_finished.emit(self.campaign_id, "failed", "Sender account not found.")
            return

        password = get_account_secret(account.id) if account.id else None
        if not password:
            camp_repo.set_campaign_status(self.campaign_id, "paused")
            self.campaign_finished.emit(
                self.campaign_id, "paused", "Missing account password in Credential Manager."
            )
            return

        camp_repo.set_campaign_status(self.campaign_id, "running", started=True)
        smtp_conn: smtplib.SMTP | None = None

        # Pre-flight deliverability & identity diagnostics
        try:
            dns_rep = check_domain_deliverability(account.email)
            if dns_rep.warnings:
                camp_repo.add_send_log(
                    self.campaign_id,
                    event="dns_warning",
                    detail=" | ".join(dns_rep.warnings),
                )
            else:
                camp_repo.add_send_log(
                    self.campaign_id,
                    event="dns_ok",
                    detail=f"MX/SPF/DMARC verified for {dns_rep.domain}",
                )
        except Exception:
            pass

        if account.email.lower() != account.username.lower() and "@" in account.username:
            camp_repo.add_send_log(
                self.campaign_id,
                event="identity_warning",
                detail=(
                    f"From ({account.email}) differs from SMTP login ({account.username}); "
                    "Gmail/DMARC may reject or spam mismatched senders."
                ),
            )

        try:
            while True:
                if self._cancel_requested:
                    camp_repo.set_campaign_status(self.campaign_id, "cancelled")
                    self.campaign_finished.emit(
                        self.campaign_id, "cancelled", "Campaign cancelled by user."
                    )
                    return

                if self._pause_requested:
                    camp_repo.set_campaign_status(self.campaign_id, "paused")
                    self.campaign_finished.emit(
                        self.campaign_id, "paused", "Campaign paused by user."
                    )
                    return

                # Refresh account quota
                fresh_acc = acc_repo.get_by_id(account.id)
                if fresh_acc and fresh_acc.remaining_today <= 0:
                    camp_repo.set_campaign_status(self.campaign_id, "paused")
                    self.campaign_finished.emit(
                        self.campaign_id,
                        "paused",
                        f"Daily limit ({fresh_acc.daily_limit}) reached for {fresh_acc.email}.",
                    )
                    return

                rec = camp_repo.claim_next_queued(self.campaign_id)
                if rec is None:
                    camp_repo.set_campaign_status(self.campaign_id, "completed", completed=True)
                    stats = camp_repo.get_stats(self.campaign_id)
                    self.campaign_finished.emit(
                        self.campaign_id,
                        "completed",
                        f"Sent: {stats.sent}, Failed: {stats.failed}, Skipped: {stats.skipped_unsubscribed}",
                    )
                    return

                try:
                    msg, msg_id = build_personalized_message(
                        account=fresh_acc or account,
                        campaign=campaign,
                        recipient_email=rec.email,
                        recipient_name=rec.name,
                        custom_fields=rec.custom_fields,
                        per_recipient_attachment=rec.attachment_path,
                    )
                    if smtp_conn is None:
                        smtp_conn = self._open_smtp(fresh_acc or account, password)
                        camp_repo.add_send_log(
                            self.campaign_id,
                            event="smtp_connect",
                            detail=f"Connected to {account.smtp_host}:{account.smtp_port} ({account.smtp_security})",
                        )
                    sender_envelope = (fresh_acc or account).email
                    try:
                        smtp_code, smtp_reply = self._send_and_capture_response(
                            smtp_conn, sender_envelope, rec.email, msg
                        )
                    except (smtplib.SMTPServerDisconnected, OSError, TimeoutError):
                        # Reconnect once after brief backoff on dropped/transient connection
                        try:
                            smtp_conn.quit()
                        except Exception:
                            pass
                        time.sleep(2.0)
                        smtp_conn = self._open_smtp(fresh_acc or account, password)
                        smtp_code, smtp_reply = self._send_and_capture_response(
                            smtp_conn, sender_envelope, rec.email, msg
                        )
                    except smtplib.SMTPResponseException as smtp_exc:
                        if 400 <= smtp_exc.smtp_code < 500:
                            # Temporary 4xx rate-limit/greylist: backoff and retry once
                            try:
                                smtp_conn.quit()
                            except Exception:
                                pass
                            time.sleep(5.0)
                            smtp_conn = self._open_smtp(fresh_acc or account, password)
                            smtp_code, smtp_reply = self._send_and_capture_response(
                                smtp_conn, sender_envelope, rec.email, msg
                            )
                        else:
                            raise

                    camp_repo.mark_sent(rec.id, account.id, msg_id)
                    camp_repo.add_send_log(
                        self.campaign_id,
                        event="smtp_accepted",
                        email=rec.email,
                        recipient_id=rec.id,
                        smtp_code=smtp_code,
                        detail=f"Accepted ({smtp_reply}) | Message-ID: {msg_id}",
                    )
                    body_html_part = msg.get_body(preferencelist=("html",))
                    body_text_part = msg.get_body(preferencelist=("plain",))
                    msg_repo.record_local_sent_message(
                        account_id=account.id,
                        message_id=msg_id,
                        in_reply_to="",
                        subject=str(msg["Subject"] or ""),
                        sender=str(msg["From"] or account.email),
                        recipients_to=rec.email,
                        body_text=body_text_part.get_content() if body_text_part else "",
                        body_html=body_html_part.get_content() if body_html_part else "",
                        has_attachments=bool(campaign.common_attachments or rec.attachment_path),
                        campaign_id=self.campaign_id,
                    )
                    self.recipient_processed.emit(self.campaign_id, rec.email, "sent")
                except Exception as exc:
                    camp_repo.mark_failed(rec.id, str(exc))
                    err_code = getattr(exc, "smtp_code", None)
                    camp_repo.add_send_log(
                        self.campaign_id,
                        event="smtp_error",
                        email=rec.email,
                        recipient_id=rec.id,
                        smtp_code=err_code if isinstance(err_code, int) else None,
                        detail=str(exc),
                    )
                    self.recipient_processed.emit(self.campaign_id, rec.email, "failed")

                self.progress_updated.emit(self.campaign_id)

                # Interruptible throttle sleep
                delay = random.uniform(
                    min(campaign.delay_min_sec, campaign.delay_max_sec),
                    max(campaign.delay_min_sec, campaign.delay_max_sec),
                )
                end_time = time.monotonic() + delay
                while time.monotonic() < end_time:
                    if self._pause_requested or self._cancel_requested:
                        break
                    time.sleep(0.5)
        except Exception as exc:
            camp_repo.set_campaign_status(self.campaign_id, "paused")
            self.campaign_finished.emit(
                self.campaign_id, "paused", f"Sending paused due to error: {exc}"
            )
        finally:
            if smtp_conn is not None:
                try:
                    smtp_conn.quit()
                except Exception:
                    pass

"""Bounce detection and RFC 3464 Delivery Status Notification (DSN) parser."""

from __future__ import annotations

import email
import re
from dataclasses import dataclass
from email.message import Message

_BOUNCE_SUBJECT_RE = re.compile(
    r"(undelivered|delivery status notification|mail delivery subsystem|"
    r"returned mail|failure notice|delivery failure|undeliverable)",
    re.IGNORECASE,
)

_BOUNCE_SENDER_RE = re.compile(
    r"(mailer-daemon|postmaster|mail-daemon|noreply-dmarc)", re.IGNORECASE
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_DIAG_RE = re.compile(
    r"(?:Diagnostic-Code:\s*[^;]+;\s*(.+)|(?:5\d{2}|4\d{2})\s+\d\.\d\.\d[^\r\n]*)",
    re.IGNORECASE,
)


@dataclass
class BounceInfo:
    is_bounce: bool
    failed_address: str = ""
    reason: str = ""
    original_message_id: str = ""


def parse_bounce_message(
    subject: str,
    sender: str,
    body_text: str,
    raw_rfc822: bytes | None = None,
) -> BounceInfo:
    """Detect bounce/undelivered emails and extract failed recipient and reason."""
    looks_like_bounce = bool(
        _BOUNCE_SUBJECT_RE.search(subject or "") or _BOUNCE_SENDER_RE.search(sender or "")
    )
    if not looks_like_bounce and not raw_rfc822:
        return BounceInfo(is_bounce=False)

    failed_addr = ""
    reason = ""
    orig_msg_id = ""

    if raw_rfc822:
        msg: Message = email.message_from_bytes(raw_rfc822)
        if msg.get_content_type() == "multipart/report":
            looks_like_bounce = True

        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "message/delivery-status":
                looks_like_bounce = True
                if part.is_multipart():
                    dsn_text = "\n".join(sub.as_string() for sub in part.get_payload())
                else:
                    payload = part.get_payload(decode=True)
                    dsn_text = (
                        payload.decode("utf-8", errors="replace")
                        if isinstance(payload, (bytes, bytearray))
                        else part.as_string()
                    )
                status_fallback = ""
                for line in dsn_text.splitlines():
                    low = line.lower()
                    if low.startswith("final-recipient:") and not failed_addr:
                        m = _EMAIL_RE.search(line)
                        if m:
                            failed_addr = m.group(0).lower()
                    elif low.startswith("diagnostic-code:"):
                        reason = line.split(":", 1)[1].strip()
                    elif low.startswith("status:") and not status_fallback:
                        status_fallback = f"SMTP Status {line.split(':', 1)[1].strip()}"
                if not reason and status_fallback:
                    reason = status_fallback
            elif ctype in ("message/rfc822", "text/rfc822-headers"):
                inner_text = (
                    "\n".join(sub.as_string() for sub in part.get_payload())
                    if part.is_multipart()
                    else part.as_string()
                )
                m_id = re.search(r"Message-ID:\s*(<[^>]+>)", inner_text, re.IGNORECASE)
                if m_id:
                    orig_msg_id = m_id.group(1).strip()

    if not looks_like_bounce:
        return BounceInfo(is_bounce=False)

    # Heuristic fallback from plain-text body
    if not failed_addr and body_text:
        for m in _EMAIL_RE.finditer(body_text):
            candidate = m.group(0).lower()
            if not _BOUNCE_SENDER_RE.search(candidate):
                failed_addr = candidate
                break

    if not reason and body_text:
        diag = _DIAG_RE.search(body_text)
        if diag:
            reason = (diag.group(1) or diag.group(0)).strip()
        else:
            reason = subject.strip() or "Undelivered / Bounced"

    return BounceInfo(
        is_bounce=True,
        failed_address=failed_addr,
        reason=reason[:400],
        original_message_id=orig_msg_id,
    )

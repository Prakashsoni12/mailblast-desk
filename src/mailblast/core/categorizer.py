"""Rule-based Gmail-style email categorizer (Primary, Promotions, Social, Updates)."""

from __future__ import annotations

import re

_SOCIAL_DOMAINS_RE = re.compile(
    r"(instagram\.com|facebookmail\.com|facebook\.com|linkedin\.com|twitter\.com|x\.com|"
    r"youtube\.com|pinterest\.com|reddit\.com|quora\.com|tiktok\.com|discord\.com|snapchat\.com)",
    re.IGNORECASE,
)
_SOCIAL_TEXT_RE = re.compile(
    r"\b(shared a post|tagged you|connection request|friend request|new follower|"
    r"commented on|liked your|replied to your tweet|endorsed you)\b",
    re.IGNORECASE,
)

_PROMO_TEXT_RE = re.compile(
    r"\b(unsubscribe|opt[\s-]?out|special offer|limited time|discount|promo code|coupon|"
    r"flash sale|black friday|cyber monday|newsletter|free trial|buy now|shop now|"
    r"save \d+%|%\s*off)\b",
    re.IGNORECASE,
)

_UPDATES_SENDER_RE = re.compile(
    r"(no-?reply|donotreply|notifications?@|alerts?@|billing@|support@|orders?@|receipts?@)",
    re.IGNORECASE,
)
_UPDATES_TEXT_RE = re.compile(
    r"\b(invoice|receipt|payment|order #|order confirmation|shipped|delivery update|"
    r"tracking number|otp|one-time password|verification code|security alert|"
    r"password reset|sign-in attempt|statement|ticket #|booking confirmed|itinerary)\b",
    re.IGNORECASE,
)


def classify_email_category(
    sender: str,
    subject: str,
    body_text: str,
    has_list_unsubscribe: bool = False,
) -> str:
    """Classify an email into 'social', 'promotions', 'updates', or 'primary'."""
    snd = sender or ""
    subj = subject or ""
    body_head = (body_text or "")[:1500]
    combined = f"{subj}\n{body_head}"

    if _SOCIAL_DOMAINS_RE.search(snd) or _SOCIAL_TEXT_RE.search(combined):
        return "social"

    if has_list_unsubscribe or _PROMO_TEXT_RE.search(combined):
        return "promotions"

    if _UPDATES_TEXT_RE.search(combined) or _UPDATES_SENDER_RE.search(snd):
        return "updates"

    return "primary"

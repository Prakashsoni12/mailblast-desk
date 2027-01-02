"""Tests for converting embedded data:image base64 logos into inline CID attachments."""

from __future__ import annotations

import base64

from mailblast.db.repositories.account_repo import Account
from mailblast.db.repositories.campaign_repo import Campaign
from mailblast.workers.send_worker import build_personalized_message


def test_build_personalized_message_converts_data_image_to_cid() -> None:
    sample_bytes = b"\xff\xd8\xff\xe0dummy-jpeg-bytes"
    b64 = base64.b64encode(sample_bytes).decode("ascii")
    html = f'<html><body><img src="data:image/jpeg;base64,{b64}" alt="Logo" /></body></html>'

    account = Account(
        id=1,
        label="SM Vibration",
        display_name="SM Vibration",
        email="info@smvibration.com",
        username="info@smvibration.com",
        provider_preset="custom",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_security="starttls",
        imap_host="imap.example.com",
        imap_port=993,
        imap_security="ssl",
    )
    campaign = Campaign(
        id=1,
        account_id=1,
        template_id=None,
        name="New Year 2027",
        subject_tpl="Happy New Year {{Name}}",
        html_body=html,
    )

    msg, _ = build_personalized_message(
        account=account,
        campaign=campaign,
        recipient_email="partner@example.com",
        recipient_name="Partner",
        custom_fields={"Name": "Partner"},
    )

    raw_str = msg.as_string()
    assert "data:image/jpeg;base64" not in raw_str

    html_related_part = msg.get_payload(1)
    assert html_related_part.get_content_type() == "multipart/related"
    related_parts = html_related_part.get_payload()
    assert len(related_parts) == 2
    assert 'src="cid:inline_1_' in related_parts[0].get_content()

    img_part = related_parts[1]
    assert img_part.get_content_type() == "image/jpeg"
    assert img_part["Content-Disposition"].startswith("inline")
    assert img_part.get_payload(decode=True) == sample_bytes

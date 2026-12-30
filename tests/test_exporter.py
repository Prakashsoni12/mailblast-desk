"""Tests for Excel campaign report export."""

from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

from mailblast.core.exporter import export_campaign_report
from mailblast.db.repositories.campaign_repo import (
    Campaign,
    CampaignRecipient,
    CampaignStats,
)


def test_export_campaign_report_creates_summary_and_recipients(tmp_path: Path) -> None:
    out_path = tmp_path / "report.xlsx"
    camp = Campaign(
        id=1,
        account_id=1,
        template_id=None,
        name="Q4 Promo",
        subject_tpl="Hi {{Name}}",
        html_body="<p>Hi</p>",
        status="completed",
    )
    stats = CampaignStats(total=2, sent=1, bounced=1)
    recipients = [
        CampaignRecipient(
            id=1,
            campaign_id=1,
            email="ok@example.com",
            name="Alice",
            custom_fields={},
            attachment_path="",
            status="sent",
            sent_at="2026-12-19T10:00:00Z",
        ),
        CampaignRecipient(
            id=2,
            campaign_id=1,
            email="bad@example.com",
            name="Bob",
            custom_fields={},
            attachment_path="",
            status="bounced",
            bounce_reason="550 5.1.1 User unknown",
        ),
    ]

    export_campaign_report(out_path, camp, stats, recipients)
    assert out_path.exists()

    wb = load_workbook(out_path)
    assert wb.sheetnames == ["Summary", "Recipients"]
    ws_rec = wb["Recipients"]
    rows = list(ws_rec.iter_rows(values_only=True))
    assert rows[0][0] == "Name"
    assert rows[1][1] == "ok@example.com"
    assert rows[2][2] == "bounced"
    assert rows[2][4] == "550 5.1.1 User unknown"
    wb.close()

"""Excel (.xlsx) campaign report exporter."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from mailblast.db.repositories.campaign_repo import (
    Campaign,
    CampaignRecipient,
    CampaignStats,
)


def export_campaign_report(
    output_path: str | Path,
    campaign: Campaign,
    stats: CampaignStats,
    recipients: list[CampaignRecipient],
) -> Path:
    """Export a formatted two-sheet Excel campaign report (Summary + Recipients)."""
    dest = Path(output_path)
    wb = Workbook()

    # Sheet 1: Summary
    ws_sum = wb.active
    ws_sum.title = "Summary"
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0B57D0", end_color="0B57D0", fill_type="solid")

    summary_rows = [
        ("Campaign Name", campaign.name),
        ("Status", campaign.status),
        ("Subject Template", campaign.subject_tpl),
        ("Created At (UTC)", campaign.created_at or ""),
        ("Started At (UTC)", campaign.started_at or ""),
        ("Completed At (UTC)", campaign.completed_at or ""),
        ("Total Recipients", stats.total),
        ("Sent", stats.sent),
        ("Failed", stats.failed),
        ("Bounced", stats.bounced),
        ("Replied", stats.replied),
        ("Queued", stats.queued),
        ("Skipped (Unsubscribed)", stats.skipped_unsubscribed),
    ]
    ws_sum.append(["Metric", "Value"])
    for cell in ws_sum[1]:
        cell.font = header_font
        cell.fill = header_fill

    for metric, value in summary_rows:
        ws_sum.append([metric, value])

    ws_sum.column_dimensions["A"].width = 28
    ws_sum.column_dimensions["B"].width = 50

    # Sheet 2: Recipients
    ws_rec = wb.create_sheet(title="Recipients")
    headers = [
        "Name",
        "Email",
        "Status",
        "Sent Time (UTC)",
        "Bounce Reason",
        "Error",
        "Replied Time (UTC)",
        "Retry Count",
    ]
    ws_rec.append(headers)
    for cell in ws_rec[1]:
        cell.font = header_font
        cell.fill = header_fill

    for rec in recipients:
        ws_rec.append(
            [
                rec.name,
                rec.email,
                rec.status,
                rec.sent_at or "",
                rec.bounce_reason or "",
                rec.error_message or "",
                rec.replied_at or "",
                rec.retry_count,
            ]
        )

    col_widths = [22, 30, 18, 26, 36, 36, 26, 12]
    for idx, width in enumerate(col_widths, start=1):
        col_letter = ws_rec.cell(row=1, column=idx).column_letter
        ws_rec.column_dimensions[col_letter].width = width

    wb.save(dest)
    return dest

"""Recipient list cleaning, validation, deduplication, and attachment checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from email.utils import parseaddr
from pathlib import Path

from email_validator import EmailNotValidError, validate_email


@dataclass
class ValidatedRecipient:
    email: str
    name: str
    custom_fields: dict[str, str]
    attachment_path: str = ""
    status: str = "queued"  # "queued" | "skipped_unsubscribed"


@dataclass
class ValidationReport:
    valid_recipients: list[ValidatedRecipient] = field(default_factory=list)
    unsubscribed_skipped: int = 0
    invalid_emails: list[tuple[int, str, str]] = field(default_factory=list)  # (row_num, raw, reason)
    duplicates_removed: int = 0
    blank_rows_removed: int = 0
    missing_attachments: list[tuple[str, str]] = field(default_factory=list)  # (email, path)


def validate_and_clean_recipients(
    rows: list[dict[str, str]],
    email_col: str,
    name_col: str | None = None,
    attachment_col: str | None = None,
    field_mapping: dict[str, str] | None = None,
    unsubscribed_emails: set[str] | None = None,
    check_mx: bool = False,
    city_col: str | None = None,
) -> ValidationReport:
    """Clean, deduplicate, and validate imported rows before queuing a campaign.

    `field_mapping` maps placeholder names (e.g. "Company") -> source column names.
    """
    report = ValidationReport()
    seen_emails: set[str] = set()
    unsub_set = {e.strip().lower() for e in (unsubscribed_emails or set())}
    mapping = field_mapping or {}

    for idx, row in enumerate(rows, start=2):
        raw_email = (row.get(email_col) or "").strip()
        if not raw_email:
            report.blank_rows_removed += 1
            continue

        parsed_name, parsed_addr = parseaddr(raw_email)
        candidate_email = (parsed_addr or raw_email).strip()

        try:
            info = validate_email(candidate_email, check_deliverability=check_mx)
            norm_email = info.normalized.lower()
        except EmailNotValidError as exc:
            report.invalid_emails.append((idx, raw_email, str(exc)))
            continue

        if norm_email in seen_emails:
            report.duplicates_removed += 1
            continue
        seen_emails.add(norm_email)

        name = ((row.get(name_col) or "").strip() if name_col else "") or parsed_name.strip()
        att_path = (row.get(attachment_col) or "").strip() if attachment_col else ""
        if att_path and not Path(att_path).is_file():
            report.missing_attachments.append((norm_email, att_path))

        custom_fields: dict[str, str] = {}
        for placeholder_key, src_col in mapping.items():
            custom_fields[placeholder_key] = (row.get(src_col) or "").strip()
        # Also include Name, Email, and mapped City in custom_fields for placeholder convenience
        if "Name" not in custom_fields and name:
            custom_fields["Name"] = name
        if "Email" not in custom_fields:
            custom_fields["Email"] = norm_email
        if city_col and "City" not in custom_fields:
            custom_fields["City"] = (row.get(city_col) or "").strip()

        if norm_email in unsub_set:
            report.unsubscribed_skipped += 1
            report.valid_recipients.append(
                ValidatedRecipient(
                    email=norm_email,
                    name=name,
                    custom_fields=custom_fields,
                    attachment_path=att_path,
                    status="skipped_unsubscribed",
                )
            )
            continue

        report.valid_recipients.append(
            ValidatedRecipient(
                email=norm_email,
                name=name,
                custom_fields=custom_fields,
                attachment_path=att_path,
                status="queued",
            )
        )

    return report

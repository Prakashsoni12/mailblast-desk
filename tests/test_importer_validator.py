"""Tests for .xlsx, .csv, .docx importing and recipient validation."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from openpyxl import Workbook

from mailblast.core.importer import load_recipients_file
from mailblast.core.validator import validate_and_clean_recipients


def test_import_xlsx_csv_docx(tmp_path: Path) -> None:
    # 1. XLSX
    xlsx_path = tmp_path / "list.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["Email", "Name", "Company"])
    ws.append(["alice@example.com", "Alice", "Acme"])
    ws.append([None, None, None])  # blank row
    wb.save(xlsx_path)

    tbl_x = load_recipients_file(xlsx_path)
    assert tbl_x.headers == ["Email", "Name", "Company"]
    assert len(tbl_x.rows) == 1
    assert tbl_x.rows[0]["Company"] == "Acme"

    # 2. CSV
    csv_path = tmp_path / "list.csv"
    csv_path.write_text("Email,Name,City\nbob@example.com,Bob,Austin\n", encoding="utf-8")
    tbl_c = load_recipients_file(csv_path)
    assert len(tbl_c.rows) == 1
    assert tbl_c.rows[0]["City"] == "Austin"

    # 3. DOCX
    docx_path = tmp_path / "list.docx"
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Email"
    table.cell(0, 1).text = "Name"
    table.cell(1, 0).text = "carol@example.com"
    table.cell(1, 1).text = "Carol"
    doc.save(str(docx_path))

    tbl_d = load_recipients_file(docx_path)
    assert len(tbl_d.rows) == 1
    assert tbl_d.rows[0]["Email"] == "carol@example.com"


def test_validator_cleans_duplicates_invalids_unsub_and_attachments(tmp_path: Path) -> None:
    existing_att = tmp_path / "brochure.pdf"
    existing_att.write_bytes(b"%PDF-1.4")

    rows = [
        {"Email": " Alice@Example.com ", "Name": "Alice", "AttachmentPath": str(existing_att)},
        {"Email": "Alice Dup <alice@example.com>", "Name": "Alice Dup", "AttachmentPath": ""},
        {"Email": "not-an-email", "Name": "Bad", "AttachmentPath": ""},
        {"Email": "", "Name": "Blank", "AttachmentPath": ""},
        {"Email": "unsub@example.com", "Name": "OptOut", "AttachmentPath": str(tmp_path / "missing.pdf")},
    ]

    rep = validate_and_clean_recipients(
        rows,
        email_col="Email",
        name_col="Name",
        attachment_col="AttachmentPath",
        unsubscribed_emails={"unsub@example.com"},
    )
    assert rep.duplicates_removed == 1
    assert rep.blank_rows_removed == 1
    assert len(rep.invalid_emails) == 1
    assert rep.unsubscribed_skipped == 1
    assert len(rep.missing_attachments) == 1
    assert len(rep.valid_recipients) == 2
    assert rep.valid_recipients[0].status == "queued"
    assert rep.valid_recipients[1].status == "skipped_unsubscribed"


def test_validator_maps_city_col() -> None:
    rows = [
        {"Email": "bob@example.com", "Name": "Bob", "Town": " Austin "},
        {"Email": "sue@example.com", "Name": "Sue", "Town": ""},
    ]
    rep = validate_and_clean_recipients(
        rows,
        email_col="Email",
        name_col="Name",
        city_col="Town",
    )
    assert len(rep.valid_recipients) == 2
    assert rep.valid_recipients[0].custom_fields["City"] == "Austin"
    assert rep.valid_recipients[1].custom_fields["City"] == ""

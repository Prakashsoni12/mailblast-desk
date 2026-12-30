"""Recipient table importer for Excel (.xlsx), CSV (.csv), and Word (.docx) files."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from openpyxl import load_workbook


@dataclass
class ImportedTable:
    headers: list[str]
    rows: list[dict[str, str]]
    source_path: str


def _normalize_headers(raw_headers: list[object]) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for idx, val in enumerate(raw_headers):
        name = str(val).strip() if val is not None else ""
        if not name:
            name = f"Column_{idx + 1}"
        count = seen.get(name, 0)
        seen[name] = count + 1
        if count > 0:
            name = f"{name}_{count + 1}"
        headers.append(name)
    return headers


def load_recipients_file(file_path: str | Path) -> ImportedTable:
    """Load tabular recipient data from .xlsx, .csv, or .docx."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return _load_xlsx(path)
    if suffix == ".csv":
        return _load_csv(path)
    if suffix == ".docx":
        return _load_docx(path)
    raise ValueError(f"Unsupported file format '{suffix}'. Use .xlsx, .csv, or .docx.")


def _load_xlsx(path: Path) -> ImportedTable:
    wb = load_workbook(filename=path, read_only=True, data_only=True)
    try:
        ws = wb.active
        row_iter = ws.iter_rows(values_only=True)
        try:
            raw_headers = list(next(row_iter))
        except StopIteration:
            return ImportedTable(headers=[], rows=[], source_path=str(path))

        headers = _normalize_headers(raw_headers)
        rows: list[dict[str, str]] = []
        for raw_row in row_iter:
            row_dict = {}
            is_blank = True
            for idx, header in enumerate(headers):
                val = raw_row[idx] if idx < len(raw_row) else None
                text = "" if val is None else str(val).strip()
                if text:
                    is_blank = False
                row_dict[header] = text
            if not is_blank:
                rows.append(row_dict)
        return ImportedTable(headers=headers, rows=rows, source_path=str(path))
    finally:
        wb.close()


def _load_csv(path: Path) -> ImportedTable:
    content = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            content = path.read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    if content is None:
        raise ValueError(f"Could not decode CSV file: {path}")

    lines = content.splitlines()
    if not lines:
        return ImportedTable(headers=[], rows=[], source_path=str(path))

    sample = "\n".join(lines[:10])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.reader(lines, dialect)
    raw_headers = next(reader, [])
    if not raw_headers:
        return ImportedTable(headers=[], rows=[], source_path=str(path))

    headers = _normalize_headers(raw_headers)
    rows: list[dict[str, str]] = []
    for raw_row in reader:
        row_dict = {}
        is_blank = True
        for idx, header in enumerate(headers):
            text = raw_row[idx].strip() if idx < len(raw_row) else ""
            if text:
                is_blank = False
            row_dict[header] = text
        if not is_blank:
            rows.append(row_dict)
    return ImportedTable(headers=headers, rows=rows, source_path=str(path))


def _load_docx(path: Path) -> ImportedTable:
    doc = Document(str(path))
    if not doc.tables:
        return ImportedTable(headers=[], rows=[], source_path=str(path))

    table = doc.tables[0]
    if len(table.rows) < 1:
        return ImportedTable(headers=[], rows=[], source_path=str(path))

    raw_headers = [cell.text.strip() for cell in table.rows[0].cells]
    headers = _normalize_headers(raw_headers)
    rows: list[dict[str, str]] = []
    for doc_row in table.rows[1:]:
        cells = [cell.text.strip() for cell in doc_row.cells]
        row_dict = {}
        is_blank = True
        for idx, header in enumerate(headers):
            text = cells[idx] if idx < len(cells) else ""
            if text:
                is_blank = False
            row_dict[header] = text
        if not is_blank:
            rows.append(row_dict)
    return ImportedTable(headers=headers, rows=rows, source_path=str(path))

"""Direct recipient entry dialog with field toggles and an Excel-like live sheet preview."""

from __future__ import annotations

from email.utils import parseaddr
from pathlib import Path

from email_validator import EmailNotValidError, validate_email
from openpyxl import Workbook
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mailblast.core.importer import ImportedTable


class DirectRecipientsDialog(QDialog):
    """Split-pane dialog: left creates/edits recipients, right previews an Excel-style sheet."""

    FIELD_DEFS: list[tuple[str, str, bool]] = [
        ("Email", "recipient@example.com", True),
        ("Name", "Full Name", False),
        ("Company", "Company / Organization", False),
        ("Phone", "+91 98765 43210", False),
        ("Address", "Street, City, State / Country", False),
    ]

    def __init__(
        self,
        existing_table: ImportedTable | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create & Manage Recipients")
        self.resize(1040, 620)

        self._rows: list[dict[str, str]] = []
        self._field_checks: dict[str, QCheckBox] = {}
        self._field_inputs: dict[str, QLineEdit] = {}
        self._field_labels: dict[str, QLabel] = {}
        self._syncing_table = False

        self._build_ui()
        if existing_table and existing_table.rows:
            self._load_existing_table(existing_table)
        self._refresh_sheet()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)

        # --- Left Pane: Field Selection & Recipient Entry Form ---
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        fields_box = QGroupBox("Select Recipient Fields")
        fields_row = QHBoxLayout(fields_box)
        fields_row.setSpacing(10)
        for field_name, _, required in self.FIELD_DEFS:
            cb = QCheckBox(f"{field_name} *" if required else field_name)
            cb.setChecked(True)
            if required:
                cb.setEnabled(False)
                cb.setToolTip("Email is required for sending.")
            else:
                cb.toggled.connect(self._on_field_toggled)
            self._field_checks[field_name] = cb
            fields_row.addWidget(cb)
        fields_row.addStretch()
        left_layout.addWidget(fields_box)

        entry_box = QGroupBox("Create New Recipient")
        entry_layout = QVBoxLayout(entry_box)
        entry_layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        for field_name, placeholder, required in self.FIELD_DEFS:
            lbl = QLabel(f"{field_name} *:" if required else f"{field_name}:")
            if required:
                lbl.setStyleSheet("font-weight: 700;")
            edit = QLineEdit()
            edit.setPlaceholderText(placeholder)
            edit.returnPressed.connect(self._add_recipient)
            self._field_labels[field_name] = lbl
            self._field_inputs[field_name] = edit
            form.addRow(lbl, edit)
        entry_layout.addLayout(form)

        self.error_lbl = QLabel("")
        self.error_lbl.setWordWrap(True)
        self.error_lbl.setStyleSheet("color: #c62828; font-size: 12px;")
        entry_layout.addWidget(self.error_lbl)

        btn_row = QHBoxLayout()
        self.add_btn = QPushButton("Add Recipient")
        self.add_btn.setObjectName("PrimaryButton")
        self.add_btn.clicked.connect(self._add_recipient)

        self.update_btn = QPushButton("Update Selected")
        self.update_btn.setEnabled(False)
        self.update_btn.clicked.connect(self._update_selected_recipient)

        self.clear_form_btn = QPushButton("Clear Form")
        self.clear_form_btn.clicked.connect(self._clear_form)

        btn_row.addWidget(self.add_btn)
        btn_row.addWidget(self.update_btn)
        btn_row.addWidget(self.clear_form_btn)
        entry_layout.addLayout(btn_row)

        left_layout.addWidget(entry_box)
        left_layout.addStretch()

        # --- Right Pane: Excel-Like Sheet Preview ---
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(8)

        sheet_hdr = QHBoxLayout()
        sheet_title = QLabel("Excel Sheet Preview")
        sheet_title.setStyleSheet("font-weight: 700; font-size: 14px;")
        self.count_lbl = QLabel("0 recipients")
        self.count_lbl.setStyleSheet("color: #64748b;")

        self.remove_row_btn = QPushButton("Remove Selected")
        self.remove_row_btn.setEnabled(False)
        self.remove_row_btn.clicked.connect(self._remove_selected_rows)

        self.clear_all_btn = QPushButton("Clear Sheet")
        self.clear_all_btn.clicked.connect(self._clear_all_rows)

        self.export_xlsx_btn = QPushButton("Export .xlsx")
        self.export_xlsx_btn.clicked.connect(self._export_xlsx)

        sheet_hdr.addWidget(sheet_title)
        sheet_hdr.addWidget(self.count_lbl)
        sheet_hdr.addStretch()
        sheet_hdr.addWidget(self.remove_row_btn)
        sheet_hdr.addWidget(self.clear_all_btn)
        sheet_hdr.addWidget(self.export_xlsx_btn)
        right_layout.addLayout(sheet_hdr)

        self.sheet_table = QTableWidget(0, len(self.FIELD_DEFS))
        self.sheet_table.setShowGrid(True)
        self.sheet_table.setAlternatingRowColors(False)
        self.sheet_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sheet_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.sheet_table.horizontalHeader().setStretchLastSection(True)
        self.sheet_table.verticalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sheet_table.setStyleSheet(
            "QTableWidget {"
            "  gridline-color: #d0d7de;"
            "  background-color: #ffffff;"
            "  color: #1f2937;"
            "  border: 1px solid #cbd5e1;"
            "}"
            "QHeaderView::section {"
            "  background-color: #f1f5f9;"
            "  color: #0f172a;"
            "  font-weight: 600;"
            "  padding: 6px 8px;"
            "  border: 1px solid #d0d7de;"
            "}"
            "QTableWidget::item:selected {"
            "  background-color: #dbeafe;"
            "  color: #0f172a;"
            "}"
        )
        self.sheet_table.itemSelectionChanged.connect(self._on_sheet_selection_changed)
        self.sheet_table.itemChanged.connect(self._on_sheet_cell_edited)
        right_layout.addWidget(self.sheet_table, 1)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setSizes([380, 640])

        # --- Bottom Footer ---
        footer = QHBoxLayout()
        hint_lbl = QLabel(
            "Tip: Email is required. Checked columns can be used as {{Email}}, {{Name}}, {{Company}}, {{Phone}}, {{Address}}."
        )
        hint_lbl.setStyleSheet("color: #64748b; font-size: 12px;")
        footer.addWidget(hint_lbl, 1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.use_btn = QPushButton("Use Recipients in Bulk Mail")
        self.use_btn.setObjectName("PrimaryButton")
        self.use_btn.clicked.connect(self._accept_recipients)
        footer.addWidget(cancel_btn)
        footer.addWidget(self.use_btn)
        root.addLayout(footer)

    def active_headers(self) -> list[str]:
        return [
            name for name, _, _ in self.FIELD_DEFS if self._field_checks[name].isChecked()
        ]

    def _on_field_toggled(self) -> None:
        for field_name, _, _ in self.FIELD_DEFS:
            visible = self._field_checks[field_name].isChecked()
            self._field_labels[field_name].setVisible(visible)
            self._field_inputs[field_name].setVisible(visible)
        self._refresh_sheet()

    def _validate_email_input(self, raw_email: str) -> tuple[str | None, str]:
        cleaned = raw_email.strip()
        if not cleaned:
            return None, "Email is required."
        _, parsed_addr = parseaddr(cleaned)
        candidate = (parsed_addr or cleaned).strip()
        try:
            info = validate_email(candidate, check_deliverability=False)
            return info.normalized.lower(), ""
        except EmailNotValidError as exc:
            return None, f"Invalid email: {exc}"

    def _collect_form_row(self) -> dict[str, str] | None:
        norm_email, err = self._validate_email_input(self._field_inputs["Email"].text())
        if norm_email is None:
            self.error_lbl.setText(err)
            self._field_inputs["Email"].setFocus()
            return None

        self.error_lbl.setText("")
        row: dict[str, str] = {"Email": norm_email}
        for field_name, _, _ in self.FIELD_DEFS:
            if field_name == "Email":
                continue
            row[field_name] = self._field_inputs[field_name].text().strip()
        return row

    def _add_recipient(self) -> None:
        row = self._collect_form_row()
        if row is None:
            return

        existing_emails = {r.get("Email", "").strip().lower() for r in self._rows}
        if row["Email"] in existing_emails:
            self.error_lbl.setText(f"'{row['Email']}' is already in the sheet.")
            self._field_inputs["Email"].setFocus()
            return

        self._rows.append(row)
        self._refresh_sheet()
        self._clear_form()
        self._field_inputs["Email"].setFocus()

    def _update_selected_recipient(self) -> None:
        selected = self.sheet_table.selectionModel().selectedRows()
        if not selected:
            return
        row_idx = selected[0].row()
        if row_idx < 0 or row_idx >= len(self._rows):
            return

        updated = self._collect_form_row()
        if updated is None:
            return

        for idx, existing in enumerate(self._rows):
            if idx != row_idx and existing.get("Email", "").strip().lower() == updated["Email"]:
                self.error_lbl.setText(f"'{updated['Email']}' already exists in row {idx + 1}.")
                return

        self._rows[row_idx] = updated
        self._refresh_sheet()
        self.sheet_table.selectRow(row_idx)

    def _remove_selected_rows(self) -> None:
        selected_rows = sorted(
            {idx.row() for idx in self.sheet_table.selectionModel().selectedRows()},
            reverse=True,
        )
        if not selected_rows:
            return
        for row_idx in selected_rows:
            if 0 <= row_idx < len(self._rows):
                self._rows.pop(row_idx)
        self._refresh_sheet()
        self._clear_form()

    def _clear_all_rows(self) -> None:
        if not self._rows:
            return
        self._rows.clear()
        self._refresh_sheet()
        self._clear_form()

    def _clear_form(self) -> None:
        self.error_lbl.setText("")
        for edit in self._field_inputs.values():
            edit.clear()
        self.sheet_table.clearSelection()
        self.update_btn.setEnabled(False)

    def _on_sheet_selection_changed(self) -> None:
        selected = self.sheet_table.selectionModel().selectedRows()
        has_sel = len(selected) > 0
        self.remove_row_btn.setEnabled(has_sel)
        self.update_btn.setEnabled(len(selected) == 1)

        if len(selected) == 1:
            row_idx = selected[0].row()
            if 0 <= row_idx < len(self._rows):
                rec = self._rows[row_idx]
                for field_name, _, _ in self.FIELD_DEFS:
                    self._field_inputs[field_name].setText(rec.get(field_name, ""))
                self.error_lbl.setText("")

    def _on_sheet_cell_edited(self, item: QTableWidgetItem) -> None:
        if self._syncing_table:
            return
        headers = self.active_headers()
        r, c = item.row(), item.column()
        if 0 <= r < len(self._rows) and 0 <= c < len(headers):
            col_name = headers[c]
            self._rows[r][col_name] = item.text().strip()
            if self.sheet_table.currentRow() == r:
                self._field_inputs[col_name].setText(self._rows[r][col_name])

    def _refresh_sheet(self) -> None:
        headers = self.active_headers()
        self._syncing_table = True
        try:
            self.sheet_table.clear()
            self.sheet_table.setColumnCount(len(headers))
            self.sheet_table.setHorizontalHeaderLabels(headers)
            self.sheet_table.setRowCount(len(self._rows))
            for r_idx, rec in enumerate(self._rows):
                for c_idx, col_name in enumerate(headers):
                    self.sheet_table.setItem(r_idx, c_idx, QTableWidgetItem(rec.get(col_name, "")))
            self.sheet_table.resizeColumnsToContents()
        finally:
            self._syncing_table = False

        n = len(self._rows)
        self.count_lbl.setText(f"{n} recipient{'s' if n != 1 else ''}")

    def _load_existing_table(self, table: ImportedTable) -> None:
        alias_map = {
            "email": "Email",
            "e-mail": "Email",
            "email address": "Email",
            "name": "Name",
            "full name": "Name",
            "company": "Company",
            "company name": "Company",
            "organization": "Company",
            "phone": "Phone",
            "mobile": "Phone",
            "telephone": "Phone",
            "address": "Address",
            "location": "Address",
        }
        for raw_row in table.rows:
            mapped: dict[str, str] = {name: "" for name, _, _ in self.FIELD_DEFS}
            for k, v in raw_row.items():
                canonical = alias_map.get(k.strip().lower())
                if canonical and not mapped[canonical]:
                    mapped[canonical] = (v or "").strip()
            if mapped["Email"]:
                self._rows.append(mapped)

    def _export_xlsx(self) -> None:
        if not self._rows:
            QMessageBox.information(self, "Nothing to Export", "Add at least one recipient first.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Recipients as Excel",
            str(Path.home() / "recipients.xlsx"),
            "Excel Workbook (*.xlsx)",
        )
        if not path:
            return
        headers = self.active_headers()
        wb = Workbook()
        ws = wb.active
        ws.title = "Recipients"
        ws.append(headers)
        for rec in self._rows:
            ws.append([rec.get(h, "") for h in headers])
        wb.save(path)
        QMessageBox.information(self, "Exported", f"Saved {len(self._rows)} recipient(s) to:\n{path}")

    def _accept_recipients(self) -> None:
        if not self._rows:
            QMessageBox.warning(
                self,
                "No Recipients",
                "Please add at least one recipient with a valid email address.",
            )
            return
        for idx, rec in enumerate(self._rows, start=1):
            norm_email, err = self._validate_email_input(rec.get("Email", ""))
            if norm_email is None:
                QMessageBox.warning(self, "Invalid Email", f"Row {idx}: {err}")
                self.sheet_table.selectRow(idx - 1)
                return
            rec["Email"] = norm_email
        self.accept()

    def to_imported_table(self) -> ImportedTable:
        headers = self.active_headers()
        rows = [{h: rec.get(h, "") for h in headers} for rec in self._rows]
        return ImportedTable(headers=headers, rows=rows, source_path="<Direct Entry>")

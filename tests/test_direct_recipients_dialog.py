"""UI and integration tests for DirectRecipientsDialog."""

from __future__ import annotations

import os

from PySide6.QtWidgets import QApplication

from mailblast.core.validator import validate_and_clean_recipients
from mailblast.ui.views.direct_recipients_dialog import DirectRecipientsDialog


def _get_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_direct_recipients_add_toggle_and_export_table() -> None:
    _get_app()
    dlg = DirectRecipientsDialog()

    # Email is required and cannot be unchecked
    assert dlg._field_checks["Email"].isChecked()
    assert not dlg._field_checks["Email"].isEnabled()

    # Empty or invalid email is rejected
    dlg._field_inputs["Email"].setText("")
    dlg._add_recipient()
    assert dlg.sheet_table.rowCount() == 0
    assert "required" in dlg.error_lbl.text().lower()

    dlg._field_inputs["Email"].setText("not-an-email")
    dlg._add_recipient()
    assert dlg.sheet_table.rowCount() == 0
    assert "invalid" in dlg.error_lbl.text().lower()

    # Add valid recipient with all fields
    dlg._field_inputs["Email"].setText("Alice@Example.com")
    dlg._field_inputs["Name"].setText("Alice Smith")
    dlg._field_inputs["Company"].setText("SM Vibration")
    dlg._field_inputs["Phone"].setText("+91 98765 43210")
    dlg._field_inputs["Address"].setText("Pune, India")
    dlg._add_recipient()

    assert dlg.sheet_table.rowCount() == 1
    assert dlg.sheet_table.columnCount() == 5
    assert dlg.sheet_table.item(0, 0).text() == "alice@example.com"
    assert dlg.sheet_table.item(0, 1).text() == "Alice Smith"
    assert dlg.sheet_table.item(0, 2).text() == "SM Vibration"
    assert dlg.sheet_table.item(0, 3).text() == "+91 98765 43210"
    assert dlg.sheet_table.item(0, 4).text() == "Pune, India"

    # Toggle off Address column and verify sheet updates
    dlg._field_checks["Address"].setChecked(False)
    assert dlg.active_headers() == ["Email", "Name", "Company", "Phone"]
    assert dlg.sheet_table.columnCount() == 4

    table = dlg.to_imported_table()
    assert table.headers == ["Email", "Name", "Company", "Phone"]
    assert len(table.rows) == 1
    assert table.rows[0]["Company"] == "SM Vibration"

    report = validate_and_clean_recipients(
        table.rows,
        email_col="Email",
        name_col="Name",
        field_mapping={"Company": "Company", "Phone": "Phone"},
    )
    assert len(report.valid_recipients) == 1
    assert report.valid_recipients[0].custom_fields["Phone"] == "+91 98765 43210"

"""Bulk Campaigns view: import recipients, map columns, validate, throttle, and monitor sends."""

from __future__ import annotations

import html as html_lib
from datetime import timezone

from PySide6.QtCore import QDateTime, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from mailblast.core.exporter import export_campaign_report
from mailblast.core.importer import ImportedTable, load_recipients_file
from mailblast.core.security import sanitize_email_html
from mailblast.core.templating import extract_placeholders, render_template_string
from mailblast.core.validator import ValidationReport, validate_and_clean_recipients
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.db.repositories.template_repo import TemplateRepository
from mailblast.ui.views.direct_recipients_dialog import DirectRecipientsDialog
from mailblast.ui.widgets.find_replace_bar import FindReplaceBar
from mailblast.ui.widgets.flow_layout import FlowLayout
from mailblast.workers.send_worker import SendWorker


class BulkPreviewDialog(QDialog):
    """Split-pane preview: left shows selected Excel variables/values, right renders the template."""

    def __init__(
        self,
        subject_tpl: str,
        html_body: str,
        placeholders: list[str],
        records: list[dict[str, object]],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.subject_tpl = subject_tpl
        self.html_body = html_body
        self.placeholders = placeholders
        self.records = records

        self.setWindowTitle("Bulk Mail Preview")
        self.resize(980, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # Recipient switcher bar
        nav_row = QHBoxLayout()
        nav_row.addWidget(QLabel("Recipient Row:"))
        self.prev_btn = QPushButton("◀ Prev")
        self.prev_btn.clicked.connect(self._prev_record)
        self.rec_combo = QComboBox()
        for idx, rec in enumerate(self.records, start=1):
            label = f"{idx}. {rec.get('name') or '(No Name)'} <{rec.get('email') or ''}>"
            self.rec_combo.addItem(label)
        self.rec_combo.currentIndexChanged.connect(self._render_current)
        self.next_btn = QPushButton("Next ▶")
        self.next_btn.clicked.connect(self._next_record)
        nav_row.addWidget(self.prev_btn)
        nav_row.addWidget(self.rec_combo, 1)
        nav_row.addWidget(self.next_btn)
        root.addLayout(nav_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: Selected variables & values
        left_w = QWidget()
        l_layout = QVBoxLayout(left_w)
        l_layout.setContentsMargins(0, 0, 6, 0)
        l_layout.addWidget(QLabel("Selected Variables & Values"))
        self.vars_table = QTableWidget(0, 2)
        self.vars_table.setHorizontalHeaderLabels(["Variable", "Value"])
        self.vars_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.vars_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        l_layout.addWidget(self.vars_table, 1)

        # Right: Rendered template preview
        right_w = QWidget()
        r_layout = QVBoxLayout(right_w)
        r_layout.setContentsMargins(6, 0, 0, 0)
        self.preview_hdr = QLabel("")
        self.preview_hdr.setWordWrap(True)
        r_layout.addWidget(self.preview_hdr)

        self.web_preview = QWebEngineView()
        self.web_preview.settings().setAttribute(
            QWebEngineSettings.WebAttribute.JavascriptEnabled, False
        )
        r_layout.addWidget(self.web_preview, 1)

        splitter.addWidget(left_w)
        splitter.addWidget(right_w)
        splitter.setSizes([320, 640])
        root.addWidget(splitter, 1)

        close_row = QHBoxLayout()
        close_row.addStretch()
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        root.addLayout(close_row)

        self._render_current()

    def _prev_record(self) -> None:
        idx = self.rec_combo.currentIndex()
        if idx > 0:
            self.rec_combo.setCurrentIndex(idx - 1)

    def _next_record(self) -> None:
        idx = self.rec_combo.currentIndex()
        if idx + 1 < self.rec_combo.count():
            self.rec_combo.setCurrentIndex(idx + 1)

    def _render_current(self) -> None:
        idx = self.rec_combo.currentIndex()
        if idx < 0 or idx >= len(self.records):
            return
        self.prev_btn.setEnabled(idx > 0)
        self.next_btn.setEnabled(idx + 1 < len(self.records))

        rec = self.records[idx]
        ctx: dict[str, str] = dict(rec.get("context", {}))  # type: ignore[arg-type]

        # Build ordered variable rows: template placeholders first, then extra mapped fields
        ordered_keys: list[str] = []
        for p in self.placeholders:
            if p not in ordered_keys:
                ordered_keys.append(p)
        for k in ctx:
            if k not in ordered_keys:
                ordered_keys.append(k)

        self.vars_table.setRowCount(len(ordered_keys))
        for r_idx, key in enumerate(ordered_keys):
            val = ctx.get(key, "")
            key_item = QTableWidgetItem(f"{{{{{key}}}}}")
            val_item = QTableWidgetItem(val if val else "(empty)")
            self.vars_table.setItem(r_idx, 0, key_item)
            self.vars_table.setItem(r_idx, 1, val_item)

        rendered_subj = render_template_string(self.subject_tpl, ctx)
        rendered_html = sanitize_email_html(render_template_string(self.html_body, ctx))
        to_disp = f"{rec.get('name')} <{rec.get('email')}>" if rec.get("name") else str(rec.get("email") or "")
        self.preview_hdr.setText(
            f"<b>To:</b> {html_lib.escape(to_disp)}<br>"
            f"<b>Subject:</b> {html_lib.escape(rendered_subj)}"
        )

        if "<html" in rendered_html.lower():
            doc_html = rendered_html
        else:
            doc_html = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<style>html{background:#fff;color:#1f1f1f;font-family:'Segoe UI',Arial,sans-serif;font-size:14px;}"
                "body{margin:0;padding:14px;}img{max-width:100%;height:auto;}</style></head>"
                f"<body>{rendered_html}</body></html>"
            )
        self.web_preview.setHtml(doc_html)

    def done(self, result: int) -> None:
        self.web_preview.setHtml("")
        self.web_preview.deleteLater()
        super().done(result)


class CampaignsView(QWidget):
    """Create, launch, pause/resume, and monitor bulk-send campaigns."""

    delivery_notification = Signal(str, str)  # (title, detail)

    CAMPAIGN_MODES = [
        ("New / Live Campaigns", "all"),
        ("Campaign History", "history"),
        ("Sent Mails", "sent"),
        ("Delivered", "delivered"),
        ("Bounced", "bounced"),
    ]

    def __init__(self, db: Database, parent=None) -> None:
        super().__init__(parent)
        self.db = db
        self.account_repo = AccountRepository(db)
        self.template_repo = TemplateRepository(db)
        self.campaign_repo = CampaignRepository(db)

        self._imported: ImportedTable | None = None
        self._validation: ValidationReport | None = None
        self._common_attachments: list[str] = []
        self._active_worker: SendWorker | None = None
        self._selected_campaign_id: int | None = None
        self._draft_campaign_id: int | None = None
        self._loading_draft_into_form = False
        self._pending_resend_campaign_ids: list[int] = []
        self._view_mode = "all"
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(300)
        self._refresh_timer.timeout.connect(self.refresh_campaigns)

        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(1200)
        self._draft_timer.timeout.connect(self._auto_save_draft)

        self._build_ui()
        self.refresh_pickers()
        self.refresh_campaigns()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)

        # --- Left: New Campaign Builder ---
        self.builder_widget = QWidget()
        b_layout = QVBoxLayout(self.builder_widget)
        b_layout.setContentsMargins(0, 0, 8, 0)

        box = QGroupBox("New Bulk Campaign")
        form = QFormLayout(box)

        self.camp_name_edit = QLineEdit()
        self.camp_name_edit.setPlaceholderText("e.g. December Partner Outreach")
        self.camp_name_edit.textChanged.connect(self._schedule_draft_save)
        form.addRow("Campaign Name:", self.camp_name_edit)

        self.from_combo = QComboBox()
        self.from_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.from_combo.setMinimumContentsLength(24)
        self.from_combo.currentIndexChanged.connect(self._schedule_draft_save)
        form.addRow("From Account:", self.from_combo)

        self.template_combo = QComboBox()
        self.template_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.template_combo.setMinimumContentsLength(24)
        self.template_combo.currentIndexChanged.connect(self._on_template_picked)
        form.addRow("Pick Template:", self.template_combo)

        self.subject_edit = QLineEdit()
        self.subject_edit.setPlaceholderText("Subject with {{Placeholders}}")
        self.subject_edit.textChanged.connect(self._schedule_draft_save)
        form.addRow("Subject:", self.subject_edit)

        self.body_edit = QTextEdit()
        self.body_edit.setMaximumHeight(130)
        self.body_edit.setPlaceholderText("<p>Hi {{Name}},</p>...")
        self.body_edit.textChanged.connect(self._schedule_draft_save)
        form.addRow("HTML Body:", self.body_edit)

        self.find_bar = FindReplaceBar(self.body_edit, allow_replace=True, parent=self)
        form.addRow("", self.find_bar)
        find_sc = QShortcut(QKeySequence("Ctrl+F"), self)
        find_sc.activated.connect(lambda: self.find_bar.open_find(show_replace=False))
        rep_sc = QShortcut(QKeySequence("Ctrl+H"), self)
        rep_sc.activated.connect(lambda: self.find_bar.open_find(show_replace=True))

        # Recipient import / direct entry
        imp_row = FlowLayout(h_spacing=6, v_spacing=6)
        self.import_btn = QPushButton("Import .xlsx / .csv / .docx")
        self.import_btn.clicked.connect(self._import_file)
        self.direct_rec_btn = QPushButton("Create / Add Recipients")
        self.direct_rec_btn.clicked.connect(self._open_direct_recipients_dialog)
        self.import_lbl = QLabel("No file loaded")
        imp_row.addWidget(self.import_btn)
        imp_row.addWidget(self.direct_rec_btn)
        imp_row.addWidget(self.import_lbl)
        form.addRow("Recipients:", imp_row)

        map_grid = QGridLayout()
        self.email_col_combo = QComboBox()
        self.name_col_combo = QComboBox()
        self.company_col_combo = QComboBox()
        self.city_col_combo = QComboBox()
        self.att_col_combo = QComboBox()
        map_grid.addWidget(QLabel("Email:"), 0, 0)
        map_grid.addWidget(self.email_col_combo, 0, 1)
        map_grid.addWidget(QLabel("Name:"), 0, 2)
        map_grid.addWidget(self.name_col_combo, 0, 3)
        map_grid.addWidget(QLabel("Company:"), 1, 0)
        map_grid.addWidget(self.company_col_combo, 1, 1)
        map_grid.addWidget(QLabel("City:"), 1, 2)
        map_grid.addWidget(self.city_col_combo, 1, 3)
        map_grid.addWidget(QLabel("AttachmentPath:"), 2, 0)
        map_grid.addWidget(self.att_col_combo, 2, 1)
        map_grid.setColumnStretch(1, 1)
        map_grid.setColumnStretch(3, 1)
        form.addRow("Column Mapping:", map_grid)

        att_row = QHBoxLayout()
        self.add_att_btn = QPushButton("Attach Common File(s)")
        self.add_att_btn.clicked.connect(self._pick_common_attachments)
        self.att_lbl = QLabel("None")
        att_row.addWidget(self.add_att_btn)
        att_row.addWidget(self.att_lbl, 1)
        form.addRow("Common Attachments:", att_row)

        delay_row = QHBoxLayout()
        self.delay_min_spin = QSpinBox()
        self.delay_min_spin.setRange(1, 300)
        self.delay_min_spin.setValue(5)
        self.delay_max_spin = QSpinBox()
        self.delay_max_spin.setRange(1, 300)
        self.delay_max_spin.setValue(15)
        delay_row.addWidget(QLabel("Min (s):"))
        delay_row.addWidget(self.delay_min_spin)
        delay_row.addWidget(QLabel("Max (s):"))
        delay_row.addWidget(self.delay_max_spin)
        delay_row.addStretch()
        form.addRow("Throttle Delay:", delay_row)

        sched_row = QHBoxLayout()
        self.schedule_check = QCheckBox("Schedule for later:")
        self.schedule_dt = QDateTimeEdit(QDateTime.currentDateTime().addSecs(300))
        self.schedule_dt.setCalendarPopup(True)
        self.schedule_dt.setEnabled(False)
        self.schedule_check.toggled.connect(self.schedule_dt.setEnabled)
        sched_row.addWidget(self.schedule_check)
        sched_row.addWidget(self.schedule_dt, 1)
        form.addRow("Schedule:", sched_row)

        self.validation_lbl = QLabel("")
        self.validation_lbl.setWordWrap(True)
        form.addRow("Validation:", self.validation_lbl)

        self.draft_status_lbl = QLabel("")
        form.addRow("", self.draft_status_lbl)

        launch_row = FlowLayout(h_spacing=6, v_spacing=6)
        self.new_draft_btn = QPushButton("New Draft")
        self.new_draft_btn.clicked.connect(self._reset_builder_for_new_draft)
        self.find_btn = QPushButton("Find / Replace")
        self.find_btn.clicked.connect(lambda: self.find_bar.open_find(show_replace=True))
        self.validate_btn = QPushButton("Validate List")
        self.validate_btn.clicked.connect(self._run_validation)
        self.preview_btn = QPushButton("Preview")
        self.preview_btn.clicked.connect(self._open_preview_dialog)
        self.launch_btn = QPushButton("Queue && Start Sending")
        self.launch_btn.setObjectName("PrimaryButton")
        self.launch_btn.clicked.connect(self._launch_campaign)
        launch_row.addWidget(self.new_draft_btn)
        launch_row.addWidget(self.find_btn)
        launch_row.addWidget(self.validate_btn)
        launch_row.addWidget(self.preview_btn)
        launch_row.addWidget(self.launch_btn)
        form.addRow(launch_row)

        b_layout.addWidget(box)
        b_layout.addStretch()
        self.builder_widget.setMinimumWidth(360)
        splitter.addWidget(self.builder_widget)

        # --- Right: Campaigns & Live Monitor ---
        monitor = QWidget()
        monitor.setMinimumWidth(420)
        m_layout = QVBoxLayout(monitor)
        m_layout.setContentsMargins(8, 0, 0, 0)
        self.monitor_title_lbl = QLabel("Campaigns & Live Delivery Queue")
        m_layout.addWidget(self.monitor_title_lbl)

        self.camp_table = QTableWidget(0, 8)
        self.camp_table.setHorizontalHeaderLabels(
            ["Campaign", "Status", "Delivered", "Sent", "Bounced", "Failed", "Queued", "Total"]
        )
        camp_hdr = self.camp_table.horizontalHeader()
        camp_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 8):
            camp_hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        camp_hdr.setMinimumSectionSize(48)
        self.camp_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.camp_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.camp_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.camp_table.itemSelectionChanged.connect(self._on_campaign_selected)
        m_layout.addWidget(self.camp_table, 1)

        self.progress_bar = QProgressBar()
        m_layout.addWidget(self.progress_bar)

        ctrl_row = FlowLayout(h_spacing=6, v_spacing=6)
        self.resume_btn = QPushButton("Start / Resume")
        self.resume_btn.clicked.connect(self._resume_selected)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self._pause_active)
        self.retry_btn = QPushButton("Retry Failed")
        self.retry_btn.clicked.connect(self._retry_failed)
        self.resend_btn = QPushButton("Resend")
        self.resend_btn.setObjectName("PrimaryButton")
        self.resend_btn.setToolTip("Resend selected recipient mail(s) or selected campaign(s) with one click")
        self.resend_btn.clicked.connect(self._resend_selected)
        self.export_btn = QPushButton("Export Excel Report")
        self.export_btn.clicked.connect(self._export_report)
        self.suppress_btn = QPushButton("Suppress Bounced")
        self.suppress_btn.clicked.connect(self._suppress_bounced)
        self.delete_camp_btn = QPushButton("Delete Campaign")
        self.delete_camp_btn.clicked.connect(self._delete_selected_campaign)
        ctrl_row.addWidget(self.resume_btn)
        ctrl_row.addWidget(self.pause_btn)
        ctrl_row.addWidget(self.retry_btn)
        ctrl_row.addWidget(self.resend_btn)
        ctrl_row.addWidget(self.export_btn)
        ctrl_row.addWidget(self.suppress_btn)
        ctrl_row.addWidget(self.delete_camp_btn)
        m_layout.addLayout(ctrl_row)

        detail_tabs = QTabWidget()

        self.rec_table = QTableWidget(0, 5)
        self.rec_table.setHorizontalHeaderLabels(
            ["Name", "Email", "Status", "Sent Time", "Bounce / Error Reason"]
        )
        rec_hdr = self.rec_table.horizontalHeader()
        rec_hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        rec_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        rec_hdr.setStretchLastSection(True)
        self.rec_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.rec_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.rec_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        detail_tabs.addTab(self.rec_table, "Recipient Delivery Log")

        diag_widget = QWidget()
        diag_layout = QVBoxLayout(diag_widget)
        diag_layout.setContentsMargins(6, 6, 6, 6)
        self.diag_filter_edit = QLineEdit()
        self.diag_filter_edit.setPlaceholderText("Filter logs by email or event (e.g. prakashsirt8982@gmail.com)...")
        self.diag_filter_edit.textChanged.connect(self._refresh_selected_details)
        diag_layout.addWidget(self.diag_filter_edit)

        self.logs_table = QTableWidget(0, 5)
        self.logs_table.setHorizontalHeaderLabels(
            ["Time (UTC)", "Event", "Email", "Code", "Server Response / Detail"]
        )
        logs_hdr = self.logs_table.horizontalHeader()
        logs_hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        logs_hdr.setStretchLastSection(True)
        self.logs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        diag_layout.addWidget(self.logs_table, 1)
        detail_tabs.addTab(diag_widget, "SMTP && DNS Diagnostics")

        m_layout.addWidget(detail_tabs, 1)

        splitter.addWidget(monitor)
        splitter.setStretchFactor(0, 45)
        splitter.setStretchFactor(1, 55)
        splitter.setSizes([450, 570])

    def refresh_pickers(self) -> None:
        self.from_combo.clear()
        for acc in self.account_repo.list_all():
            self.from_combo.addItem(
                f"{acc.label} <{acc.email}> ({acc.remaining_today}/{acc.daily_limit} left)",
                acc.id,
            )

        self.template_combo.blockSignals(True)
        self.template_combo.clear()
        self.template_combo.addItem("-- Custom / Blank --", None)
        for tpl in self.template_repo.list_all():
            self.template_combo.addItem(tpl.name, tpl.id)
        self.template_combo.blockSignals(False)

    def select_template(self, template_id: int) -> None:
        self.refresh_pickers()
        idx = self.template_combo.findData(template_id)
        if idx >= 0:
            self.template_combo.setCurrentIndex(idx)

    def _on_template_picked(self) -> None:
        tpl_id = self.template_combo.currentData()
        if tpl_id is None:
            return
        tpl = self.template_repo.get_by_id(int(tpl_id))
        if tpl:
            self.subject_edit.setText(tpl.subject_tpl)
            self.body_edit.setPlainText(tpl.html_body)

    def _schedule_draft_save(self) -> None:
        if self._loading_draft_into_form:
            return
        self._draft_timer.start()

    def _auto_save_draft(self) -> None:
        if self._loading_draft_into_form:
            return
        account_id = self.from_combo.currentData()
        if account_id is None:
            return
        name = self.camp_name_edit.text().strip()
        subject = self.subject_edit.text().strip()
        html = self.body_edit.toPlainText().strip()
        if not (name or subject or html):
            return
        saved = self.campaign_repo.save_draft_campaign(
            Campaign(
                id=self._draft_campaign_id,
                account_id=int(account_id),
                template_id=self.template_combo.currentData(),
                name=name or (subject[:40] if subject else "Untitled Draft"),
                subject_tpl=self.subject_edit.text(),
                html_body=self.body_edit.toPlainText(),
                status="draft",
                delay_min_sec=self.delay_min_spin.value(),
                delay_max_sec=self.delay_max_spin.value(),
                common_attachments=list(self._common_attachments),
            )
        )
        self._draft_campaign_id = saved.id
        self.draft_status_lbl.setText("Draft saved automatically")
        self.refresh_campaigns()

    def _reset_builder_for_new_draft(self) -> None:
        if self._draft_timer.isActive():
            self._draft_timer.stop()
        self._loading_draft_into_form = True
        try:
            self._draft_campaign_id = None
            self.camp_name_edit.clear()
            self.subject_edit.clear()
            self.body_edit.clear()
            self.template_combo.setCurrentIndex(0)
            self._common_attachments = []
            self.att_lbl.setText("None")
            self.draft_status_lbl.setText("")
        finally:
            self._loading_draft_into_form = False

    def _import_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Recipient List",
            "",
            "Spreadsheets & Word (*.xlsx *.csv *.docx)",
        )
        if not path:
            return
        try:
            self._imported = load_recipients_file(path)
        except Exception as exc:
            QMessageBox.critical(self, "Import Error", str(exc))
            return

        self.import_lbl.setText(f"{len(self._imported.rows)} rows loaded")
        self._populate_column_combos(self._imported.headers)
        self._run_validation()

    def _open_direct_recipients_dialog(self) -> None:
        dlg = DirectRecipientsDialog(existing_table=self._imported, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._imported = dlg.to_imported_table()
        self.import_lbl.setText(f"{len(self._imported.rows)} recipient(s) added")
        self._populate_column_combos(self._imported.headers)
        self._run_validation()

    def _populate_column_combos(self, headers: list[str]) -> None:
        self.email_col_combo.clear()
        self.name_col_combo.clear()
        self.company_col_combo.clear()
        self.city_col_combo.clear()
        self.att_col_combo.clear()

        self.name_col_combo.addItem("(None)", "")
        self.company_col_combo.addItem("(None)", "")
        self.city_col_combo.addItem("(None)", "")
        self.att_col_combo.addItem("(None)", "")

        for h in headers:
            self.email_col_combo.addItem(h, h)
            self.name_col_combo.addItem(h, h)
            self.company_col_combo.addItem(h, h)
            self.city_col_combo.addItem(h, h)
            self.att_col_combo.addItem(h, h)

        # Auto-select common column names (exact match preferred over substring)
        email_idx = next(
            (i for i, h in enumerate(headers) if h.strip().lower() in ("email", "e-mail", "email address")),
            next((i for i, h in enumerate(headers) if "email" in h.lower() or "e-mail" in h.lower()), -1),
        )
        if email_idx >= 0:
            self.email_col_combo.setCurrentIndex(email_idx)

        company_idx = next(
            (i for i, h in enumerate(headers) if h.strip().lower() in ("company", "company name", "organization", "organisation", "firm")),
            next((i for i, h in enumerate(headers) if "company" in h.lower() or "org" in h.lower()), -1),
        )
        if company_idx >= 0:
            self.company_col_combo.setCurrentIndex(company_idx + 1)

        city_idx = next(
            (i for i, h in enumerate(headers) if h.strip().lower() in ("city", "town", "location")),
            next((i for i, h in enumerate(headers) if "city" in h.lower()), -1),
        )
        if city_idx >= 0:
            self.city_col_combo.setCurrentIndex(city_idx + 1)

        for idx, h in enumerate(headers):
            low = h.strip().lower()
            if low in ("name", "full name", "fullname", "first name"):
                self.name_col_combo.setCurrentIndex(idx + 1)
            elif "attach" in low:
                self.att_col_combo.setCurrentIndex(idx + 1)

    def _pick_common_attachments(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Select Attachment(s)")
        if paths:
            self._common_attachments = paths
            self.att_lbl.setText(f"{len(paths)} file(s) attached")

    def _run_validation(self) -> bool:
        if not self._imported or not self._imported.rows:
            self.validation_lbl.setText("Import a recipient file first.")
            return False

        email_col = str(self.email_col_combo.currentData() or "")
        name_col = str(self.name_col_combo.currentData() or "") or None
        company_col = str(self.company_col_combo.currentData() or "") or None
        city_col = str(self.city_col_combo.currentData() or "") or None
        att_col = str(self.att_col_combo.currentData() or "") or None

        placeholders = extract_placeholders(
            self.subject_edit.text(), self.body_edit.toPlainText()
        )
        field_mapping = {}
        for p in placeholders:
            if p.lower() == "company" and company_col:
                field_mapping[p] = company_col
                continue
            if p.lower() == "city" and city_col:
                field_mapping[p] = city_col
                continue
            for h in self._imported.headers:
                if h.lower() == p.lower():
                    field_mapping[p] = h
                    break
        if company_col and "Company" not in field_mapping:
            field_mapping["Company"] = company_col
        if city_col and "City" not in field_mapping:
            field_mapping["City"] = city_col

        unsub = self.campaign_repo.get_unsubscribed_emails()
        self._validation = validate_and_clean_recipients(
            self._imported.rows,
            email_col=email_col,
            name_col=name_col,
            city_col=city_col,
            attachment_col=att_col,
            field_mapping=field_mapping,
            unsubscribed_emails=unsub,
        )
        r = self._validation
        ready = sum(1 for rec in r.valid_recipients if rec.status == "queued")
        summary = (
            f"Ready: {ready} | Invalid: {len(r.invalid_emails)} | "
            f"Duplicates removed: {r.duplicates_removed} | "
            f"Unsubscribed skipped: {r.unsubscribed_skipped} | "
            f"Missing attachments: {len(r.missing_attachments)}"
        )
        if r.invalid_emails:
            samples = ", ".join(f"Row {row}: '{val}'" for row, val, _ in r.invalid_emails[:3])
            summary += f"\nInvalid samples: {samples}"
        self.validation_lbl.setText(summary)
        return ready > 0

    def _open_preview_dialog(self) -> None:
        subject_tpl = self.subject_edit.text()
        html_body = self.body_edit.toPlainText()
        if not (subject_tpl.strip() or html_body.strip()):
            QMessageBox.information(
                self, "Nothing to Preview", "Enter a Subject or HTML Body (or pick a template) first."
            )
            return

        placeholders = extract_placeholders(subject_tpl, html_body)
        records: list[dict[str, object]] = []

        if self._imported and self._imported.rows:
            self._run_validation()
            if self._validation and self._validation.valid_recipients:
                for rec in self._validation.valid_recipients[:200]:
                    ctx = dict(rec.custom_fields)
                    ctx.setdefault("Name", rec.name)
                    ctx.setdefault("Email", rec.email)
                    if rec.attachment_path:
                        ctx.setdefault("AttachmentPath", rec.attachment_path)
                    records.append(
                        {"email": rec.email, "name": rec.name, "context": ctx}
                    )
            else:
                email_col = str(self.email_col_combo.currentData() or "")
                name_col = str(self.name_col_combo.currentData() or "")
                company_col = str(self.company_col_combo.currentData() or "")
                city_col = str(self.city_col_combo.currentData() or "")
                for row in self._imported.rows[:50]:
                    ctx = {p: row.get(p, "") for p in placeholders if p in row}
                    if name_col:
                        ctx["Name"] = row.get(name_col, "")
                    if email_col:
                        ctx["Email"] = row.get(email_col, "")
                    if company_col:
                        ctx["Company"] = row.get(company_col, "")
                    if city_col:
                        ctx["City"] = row.get(city_col, "")
                    records.append(
                        {
                            "email": row.get(email_col, ""),
                            "name": row.get(name_col, ""),
                            "context": ctx,
                        }
                    )
        else:
            sample_ctx = {p: f"[{p}]" for p in placeholders}
            records.append(
                {
                    "email": "sample@example.com",
                    "name": sample_ctx.get("Name", "Sample Recipient"),
                    "context": sample_ctx,
                }
            )

        dlg = BulkPreviewDialog(
            subject_tpl=subject_tpl,
            html_body=html_body,
            placeholders=placeholders,
            records=records,
            parent=self,
        )
        dlg.exec()

    def _launch_campaign(self) -> None:
        account_id = self.from_combo.currentData()
        if account_id is None:
            QMessageBox.warning(self, "No Account", "Add a mail account in Settings first.")
            return
        if not self._run_validation() or not self._validation:
            QMessageBox.warning(self, "No Valid Recipients", "No valid recipients to send.")
            return

        name = self.camp_name_edit.text().strip() or "Untitled Campaign"
        subject = self.subject_edit.text().strip()
        html = self.body_edit.toPlainText()
        if not subject or not html:
            QMessageBox.warning(self, "Missing Content", "Subject and HTML body are required.")
            return

        is_scheduled = self.schedule_check.isChecked()
        scheduled_iso = (
            self.schedule_dt.dateTime().toPython().astimezone(timezone.utc).isoformat()
            if is_scheduled
            else None
        )

        campaign_obj = Campaign(
            id=self._draft_campaign_id,
            account_id=int(account_id),
            template_id=self.template_combo.currentData(),
            name=name,
            subject_tpl=subject,
            html_body=html,
            status="scheduled" if is_scheduled else "queued",
            scheduled_at=scheduled_iso,
            delay_min_sec=self.delay_min_spin.value(),
            delay_max_sec=self.delay_max_spin.value(),
            common_attachments=list(self._common_attachments),
        )
        if self._draft_timer.isActive():
            self._draft_timer.stop()
        if self._draft_campaign_id is not None:
            campaign = self.campaign_repo.launch_draft_campaign(
                campaign_obj,
                self._validation.valid_recipients,
            )
        else:
            campaign = self.campaign_repo.create_campaign(
                campaign_obj,
                self._validation.valid_recipients,
            )
        self._draft_campaign_id = None
        self.draft_status_lbl.setText("")
        self._selected_campaign_id = campaign.id
        self.refresh_campaigns()
        if is_scheduled:
            QMessageBox.information(
                self, "Scheduled", f"Campaign '{name}' scheduled for {self.schedule_dt.text()}."
            )
        elif campaign.id is not None:
            self._start_worker(campaign.id)

    def start_scheduled_if_idle(self) -> None:
        """Called periodically by MainWindow to launch due scheduled campaigns."""
        if self._active_worker and self._active_worker.isRunning():
            return
        due = self.campaign_repo.list_due_scheduled_campaigns()
        if due and due[0].id is not None:
            self._start_worker(due[0].id)

    def _suppress_bounced(self) -> None:
        if self._selected_campaign_id is None:
            return
        added = self.campaign_repo.suppress_bounced_from_campaign(self._selected_campaign_id)
        QMessageBox.information(
            self,
            "Suppression List Updated",
            f"Added {added} bounced address(es) to the global unsubscribe list.",
        )

    def _start_worker(self, campaign_id: int) -> None:
        if self._active_worker and self._active_worker.isRunning():
            QMessageBox.information(
                self, "Busy", "Another campaign is currently sending. Pause it first."
            )
            return
        self._active_worker = SendWorker(self.db, campaign_id, parent=self)
        self._active_worker.progress_updated.connect(lambda _cid: self._refresh_timer.start())
        self._active_worker.campaign_finished.connect(self._on_campaign_finished)
        self._active_worker.start()
        self.refresh_campaigns()

    def _on_campaign_finished(self, campaign_id: int, final_status: str, summary: str) -> None:
        self.refresh_campaigns()
        self.refresh_pickers()
        self.delivery_notification.emit(
            f"Campaign {final_status.title()}", summary
        )
        if final_status != "paused" and self._pending_resend_campaign_ids:
            next_id = self._pending_resend_campaign_ids.pop(0)
            self._selected_campaign_id = next_id
            self._start_worker(next_id)

    def _on_campaign_selected(self) -> None:
        items = self.camp_table.selectedItems()
        if not items:
            return
        cid = items[0].data(Qt.ItemDataRole.UserRole)
        self._selected_campaign_id = int(cid) if cid is not None else None
        if self._selected_campaign_id is not None:
            camp = self.campaign_repo.get_campaign(self._selected_campaign_id)
            if camp and camp.status == "draft":
                self._load_draft_into_builder(camp)
        self._refresh_selected_details()

    def _load_draft_into_builder(self, camp: Campaign) -> None:
        self._loading_draft_into_form = True
        try:
            self._draft_campaign_id = camp.id
            acc_idx = self.from_combo.findData(camp.account_id)
            if acc_idx >= 0:
                self.from_combo.setCurrentIndex(acc_idx)
            tpl_idx = self.template_combo.findData(camp.template_id)
            if tpl_idx >= 0:
                self.template_combo.setCurrentIndex(tpl_idx)
            self.camp_name_edit.setText(camp.name)
            self.subject_edit.setText(camp.subject_tpl)
            self.body_edit.setPlainText(camp.html_body)
            self.delay_min_spin.setValue(camp.delay_min_sec)
            self.delay_max_spin.setValue(camp.delay_max_sec)
            self._common_attachments = list(camp.common_attachments)
            self.att_lbl.setText(
                f"{len(self._common_attachments)} file(s) attached"
                if self._common_attachments
                else "None"
            )
            self.draft_status_lbl.setText("Loaded saved draft")
        finally:
            self._loading_draft_into_form = False

    def _refresh_selected_details(self) -> None:
        if not self._selected_campaign_id:
            self.rec_table.setRowCount(0)
            self.logs_table.setRowCount(0)
            return
        stats = self.campaign_repo.get_stats(self._selected_campaign_id)
        done = stats.sent + stats.failed + stats.bounced + stats.skipped_unsubscribed
        self.progress_bar.setMaximum(max(1, stats.total))
        self.progress_bar.setValue(done)
        remaining = stats.queued + stats.sending
        camp = self.campaign_repo.get_campaign(self._selected_campaign_id)
        if remaining > 0 and camp is not None:
            avg_delay = (camp.delay_min_sec + camp.delay_max_sec) / 2.0
            eta_sec = int(remaining * avg_delay)
            if eta_sec >= 3600:
                eta_str = f"~{eta_sec // 3600}h {(eta_sec % 3600) // 60}m left"
            elif eta_sec >= 60:
                eta_str = f"~{max(1, eta_sec // 60)}m left"
            else:
                eta_str = f"~{eta_sec}s left"
            self.progress_bar.setFormat(f"%v / %m (%p%) — {eta_str}")
        else:
            self.progress_bar.setFormat("%v / %m (%p%)")

        recipients = self.campaign_repo.list_recipients(self._selected_campaign_id)
        if self._view_mode in ("sent", "delivered"):
            recipients = [r for r in recipients if r.status in ("sent", "replied")]
        elif self._view_mode == "bounced":
            recipients = [r for r in recipients if r.status == "bounced"]

        self.rec_table.setUpdatesEnabled(False)
        try:
            self.rec_table.setRowCount(len(recipients))
            for row_idx, rec in enumerate(recipients):
                reason = rec.bounce_reason or rec.error_message or ""
                vals = [rec.name, rec.email, rec.status, rec.sent_at or "", reason]
                for col_idx, val in enumerate(vals):
                    item = QTableWidgetItem(val)
                    if col_idx == 0:
                        item.setData(Qt.ItemDataRole.UserRole, rec.id)
                    self.rec_table.setItem(row_idx, col_idx, item)
        finally:
            self.rec_table.setUpdatesEnabled(True)

        filt = self.diag_filter_edit.text().strip().lower()
        logs = self.campaign_repo.list_send_logs(self._selected_campaign_id)
        if filt:
            logs = [
                lg for lg in logs
                if filt in lg["email"].lower()
                or filt in lg["event"].lower()
                or filt in lg["detail"].lower()
            ]
        self.logs_table.setUpdatesEnabled(False)
        try:
            self.logs_table.setRowCount(len(logs))
            for row_idx, lg in enumerate(logs):
                vals = [
                    lg["created_at"][:19],
                    lg["event"],
                    lg["email"],
                    str(lg["smtp_code"]) if lg["smtp_code"] is not None else "",
                    lg["detail"],
                ]
                for col_idx, val in enumerate(vals):
                    self.logs_table.setItem(row_idx, col_idx, QTableWidgetItem(val))
        finally:
            self.logs_table.setUpdatesEnabled(True)

    def _export_report(self) -> None:
        if self._selected_campaign_id is None:
            QMessageBox.information(self, "Select Campaign", "Select a campaign to export first.")
            return
        camp = self.campaign_repo.get_campaign(self._selected_campaign_id)
        if not camp:
            return
        default_name = f"{camp.name.replace(' ', '_')}_report.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Campaign Report", default_name, "Excel Workbook (*.xlsx)"
        )
        if not path:
            return
        stats = self.campaign_repo.get_stats(self._selected_campaign_id)
        recipients = self.campaign_repo.list_recipients(self._selected_campaign_id)
        export_campaign_report(path, camp, stats, recipients)
        QMessageBox.information(self, "Exported", f"Report saved to:\n{path}")

    def _resume_selected(self) -> None:
        if self._selected_campaign_id is not None:
            camp = self.campaign_repo.get_campaign(self._selected_campaign_id)
            if camp and camp.status == "draft":
                QMessageBox.information(
                    self,
                    "Draft Campaign",
                    "This campaign is a draft. Import/validate recipients and click 'Queue & Start Sending' to launch it.",
                )
                return
            self._start_worker(self._selected_campaign_id)

    def _pause_active(self) -> None:
        if self._active_worker and self._active_worker.isRunning():
            self._active_worker.request_pause()

    def _retry_failed(self) -> None:
        if self._selected_campaign_id is None:
            return
        count = self.campaign_repo.requeue_failed(self._selected_campaign_id)
        if count == 0:
            QMessageBox.information(self, "Retry Failed", "No failed recipients in this campaign.")
            return
        self.refresh_campaigns()
        self._start_worker(self._selected_campaign_id)

    def _resend_selected(self) -> None:
        """One-click resend for selected recipient mail(s) or multi-selected campaign(s)."""
        if self._active_worker and self._active_worker.isRunning():
            QMessageBox.information(
                self, "Busy", "Another campaign is currently sending. Pause it first."
            )
            return

        selected_rec_rows = sorted(
            {idx.row() for idx in self.rec_table.selectionModel().selectedRows()}
        )
        created_ids: list[int] = []

        if selected_rec_rows and self._selected_campaign_id is not None:
            rec_ids: list[int] = []
            for r in selected_rec_rows:
                item = self.rec_table.item(r, 0)
                if item is not None:
                    rid = item.data(Qt.ItemDataRole.UserRole)
                    if rid is not None:
                        rec_ids.append(int(rid))
            if rec_ids:
                new_camp = self.campaign_repo.create_resend_campaign(
                    self._selected_campaign_id, recipient_ids=rec_ids
                )
                if new_camp and new_camp.id is not None:
                    created_ids.append(new_camp.id)
        else:
            selected_camp_rows = sorted(
                {idx.row() for idx in self.camp_table.selectionModel().selectedRows()}
            )
            camp_ids: list[int] = []
            for r in selected_camp_rows:
                item = self.camp_table.item(r, 0)
                if item is not None:
                    cid = item.data(Qt.ItemDataRole.UserRole)
                    if cid is not None:
                        camp_ids.append(int(cid))
            for cid in camp_ids:
                new_camp = self.campaign_repo.create_resend_campaign(cid)
                if new_camp and new_camp.id is not None:
                    created_ids.append(new_camp.id)

        if not created_ids:
            QMessageBox.information(
                self,
                "Resend",
                "Select one or more sent/campaign mails to resend.",
            )
            return

        first_id = created_ids[0]
        self._pending_resend_campaign_ids = created_ids[1:]
        self._selected_campaign_id = first_id
        self.refresh_campaigns()
        self._start_worker(first_id)

    def set_view_mode(self, mode: str) -> None:
        """Switch between builder/live view and filtered campaign history modes."""
        self._view_mode = mode
        show_builder = mode == "all"
        self.builder_widget.setVisible(show_builder)
        titles = {
            "all": "Campaigns & Live Delivery Queue",
            "history": "Campaign History (All Sent & Completed Campaigns)",
            "sent": "Campaign History — Sent Mails",
            "delivered": "Campaign History — Delivered Mails",
            "bounced": "Campaign History — Bounced Mails",
        }
        self.monitor_title_lbl.setText(titles.get(mode, "Campaigns & Live Delivery Queue"))
        self.refresh_campaigns()

    def _delete_selected_campaign(self) -> None:
        if self._selected_campaign_id is None:
            QMessageBox.information(self, "Select Campaign", "Select a campaign to delete first.")
            return
        if (
            self._active_worker
            and self._active_worker.isRunning()
            and self._active_worker.campaign_id == self._selected_campaign_id
        ):
            QMessageBox.warning(
                self,
                "Campaign Running",
                "Pause the running campaign before deleting it.",
            )
            return
        camp = self.campaign_repo.get_campaign(self._selected_campaign_id)
        if not camp:
            return
        reply = QMessageBox.question(
            self,
            "Delete Campaign",
            f"Delete campaign '{camp.name}' and all its delivery history?",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if self._draft_campaign_id == self._selected_campaign_id:
            self._draft_campaign_id = None
        self.campaign_repo.delete_campaign(self._selected_campaign_id)
        self._selected_campaign_id = None
        self.rec_table.setRowCount(0)
        self.logs_table.setRowCount(0)
        self.refresh_campaigns()

    def refresh_campaigns(self) -> None:
        all_campaigns = self.campaign_repo.list_campaigns()
        filtered: list[tuple[Campaign, object]] = []
        for camp in all_campaigns:
            stats = self.campaign_repo.get_stats(camp.id) if camp.id else None
            delivered_cnt = (stats.sent + stats.replied) if stats else 0
            sent_cnt = (stats.sent + stats.replied + stats.bounced) if stats else 0
            bounced_cnt = stats.bounced if stats else 0
            if self._view_mode == "history" and camp.status == "draft":
                continue
            if self._view_mode == "sent" and sent_cnt == 0:
                continue
            if self._view_mode == "delivered" and delivered_cnt == 0:
                continue
            if self._view_mode == "bounced" and bounced_cnt == 0:
                continue
            filtered.append((camp, stats))

        self.camp_table.blockSignals(True)
        self.camp_table.setUpdatesEnabled(False)
        try:
            self.camp_table.setRowCount(len(filtered))
            selected_row = -1
            for row_idx, (camp, stats) in enumerate(filtered):
                delivered_cnt = (stats.sent + stats.replied) if stats else 0
                sent_cnt = (stats.sent + stats.replied + stats.bounced) if stats else 0
                bounced_cnt = stats.bounced if stats else 0
                vals = [
                    camp.name,
                    camp.status,
                    str(delivered_cnt),
                    str(sent_cnt),
                    str(bounced_cnt),
                    str(stats.failed if stats else 0),
                    str(stats.queued if stats else 0),
                    str(stats.total if stats else 0),
                ]
                for col_idx, val in enumerate(vals):
                    item = QTableWidgetItem(val)
                    if col_idx == 0:
                        item.setData(Qt.ItemDataRole.UserRole, camp.id)
                    self.camp_table.setItem(row_idx, col_idx, item)
                if camp.id == self._selected_campaign_id:
                    selected_row = row_idx
            if selected_row >= 0:
                self.camp_table.selectRow(selected_row)
            elif filtered and self._selected_campaign_id is None:
                self._selected_campaign_id = filtered[0][0].id
                self.camp_table.selectRow(0)
        finally:
            self.camp_table.setUpdatesEnabled(True)
            self.camp_table.blockSignals(False)

        if self._selected_campaign_id is not None:
            self._refresh_selected_details()

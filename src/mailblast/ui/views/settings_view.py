"""Settings & Mail Account Setup view."""

from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mailblast import __version__
from mailblast.config.providers import PROVIDER_PRESETS
from mailblast.config.settings import AppSettings, get_app_data_dir
from mailblast.core.ai_assistant import (
    AI_PROVIDER_PRESETS,
    AI_TONE_OPTIONS,
    verify_ai_connection,
)
from mailblast.core.connection_tester import ConnectionTestResult, test_account_connections
from mailblast.core.dns_check import check_domain_deliverability
from mailblast.core.memory_optimizer import (
    MEMORY_MODE_OPTIONS,
    compute_memory_budget,
    get_process_memory_mb,
    get_system_total_ram_mb,
)
from mailblast.core.security import get_account_secret, get_ai_api_key, save_ai_api_key
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import CampaignRepository
from mailblast.ui.views.signature_dialog import SignatureDialog
from mailblast.ui.widgets.find_replace_bar import FindReplaceBar


class _ConnectionTestThread(QThread):
    finished_result = Signal(object)

    def __init__(self, kwargs: dict, parent=None) -> None:
        super().__init__(parent)
        self.kwargs = kwargs

    def run(self) -> None:
        res = test_account_connections(**self.kwargs)
        self.finished_result.emit(res)


class _AiTestThread(QThread):
    finished_result = Signal(bool, str)

    def __init__(self, provider: str, base_url: str, model: str, api_key: str, parent=None) -> None:
        super().__init__(parent)
        self.provider = provider
        self.base_url = base_url
        self.model = model
        self.api_key = api_key

    def run(self) -> None:
        ok, msg = verify_ai_connection(self.provider, self.base_url, self.model, self.api_key)
        self.finished_result.emit(ok, msg)


class SettingsView(QWidget):
    """Account management, theme selection, notifications, and GitHub update settings."""

    theme_changed = Signal(str)
    settings_saved = Signal(object)
    account_saved = Signal(int)
    check_updates_requested = Signal(str)
    memory_trim_requested = Signal()

    def __init__(
        self,
        account_repo: AccountRepository,
        settings: AppSettings,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.account_repo = account_repo
        self.campaign_repo = CampaignRepository(account_repo.db)
        self.settings = settings
        self._editing_account_id: int | None = None
        self._editing_signature_html: str = ""
        self._test_thread: _ConnectionTestThread | None = None
        self._ai_test_thread: _AiTestThread | None = None

        self._build_ui()
        self._load_accounts_table()
        self._load_unsubscribed_table()
        self._load_preferences()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)
        scroll.setWidget(container)

        find_top = QHBoxLayout()
        find_btn = QPushButton("Find in Settings (Ctrl+F)")
        find_top.addStretch()
        find_top.addWidget(find_btn)
        layout.addLayout(find_top)

        # --- Section 1: Mail Accounts ---
        accounts_box = QGroupBox("Mail Accounts (App Passwords & Custom SMTP/IMAP)")
        acc_layout = QVBoxLayout(accounts_box)

        self.accounts_table = QTableWidget(0, 5)
        self.accounts_table.setHorizontalHeaderLabels(
            ["Label", "Email", "Provider", "Daily Limit", "Default"]
        )
        self.accounts_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.accounts_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.accounts_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.accounts_table.setMinimumHeight(140)
        self.accounts_table.itemSelectionChanged.connect(self._on_table_selection)
        acc_layout.addWidget(self.accounts_table)

        btn_row = QHBoxLayout()
        self.new_acc_btn = QPushButton("New Account")
        self.new_acc_btn.clicked.connect(self._reset_account_form)
        self.delete_acc_btn = QPushButton("Delete Selected")
        self.delete_acc_btn.clicked.connect(self._delete_selected_account)
        btn_row.addWidget(self.new_acc_btn)
        btn_row.addWidget(self.delete_acc_btn)
        btn_row.addStretch()
        acc_layout.addLayout(btn_row)

        # Account Form
        form = QFormLayout()
        form.setSpacing(8)

        self.preset_combo = QComboBox()
        for key, preset in PROVIDER_PRESETS.items():
            self.preset_combo.addItem(preset.display_name, key)
        self.preset_combo.currentIndexChanged.connect(self._apply_preset)
        form.addRow("Provider Preset:", self.preset_combo)

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        form.addRow("", self.hint_label)

        self.label_edit = QLineEdit()
        self.label_edit.setPlaceholderText("e.g. Sales Mailbox")
        form.addRow("Account Label:", self.label_edit)

        self.display_name_edit = QLineEdit()
        self.display_name_edit.setPlaceholderText("e.g. Jane Doe")
        form.addRow("Display Name:", self.display_name_edit)

        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("you@company.com")
        form.addRow("Email Address:", self.email_edit)

        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Usually same as Email Address")
        form.addRow("Login Username:", self.username_edit)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("App Password or SMTP/IMAP Password")
        form.addRow("Password / App Password:", self.password_edit)

        smtp_row = QHBoxLayout()
        self.smtp_host_edit = QLineEdit()
        self.smtp_host_edit.setPlaceholderText("smtp.example.com")
        self.smtp_port_spin = QSpinBox()
        self.smtp_port_spin.setRange(1, 65535)
        self.smtp_port_spin.setValue(587)
        self.smtp_sec_combo = QComboBox()
        self.smtp_sec_combo.addItems(["STARTTLS", "SSL", "NONE"])
        smtp_row.addWidget(self.smtp_host_edit, 3)
        smtp_row.addWidget(self.smtp_port_spin, 1)
        smtp_row.addWidget(self.smtp_sec_combo, 1)
        form.addRow("SMTP (Host / Port / TLS):", smtp_row)

        imap_row = QHBoxLayout()
        self.imap_host_edit = QLineEdit()
        self.imap_host_edit.setPlaceholderText("imap.example.com (blank for send-only)")
        self.imap_port_spin = QSpinBox()
        self.imap_port_spin.setRange(1, 65535)
        self.imap_port_spin.setValue(993)
        self.imap_sec_combo = QComboBox()
        self.imap_sec_combo.addItems(["SSL", "STARTTLS", "NONE"])
        imap_row.addWidget(self.imap_host_edit, 3)
        imap_row.addWidget(self.imap_port_spin, 1)
        imap_row.addWidget(self.imap_sec_combo, 1)
        form.addRow("IMAP (Host / Port / TLS):", imap_row)

        self.daily_limit_spin = QSpinBox()
        self.daily_limit_spin.setRange(1, 50000)
        self.daily_limit_spin.setValue(400)
        form.addRow("Daily Send Limit:", self.daily_limit_spin)

        self.default_acc_check = QCheckBox("Set as default 'From' account")
        form.addRow("", self.default_acc_check)

        acc_layout.addLayout(form)

        action_row = QHBoxLayout()
        self.test_conn_btn = QPushButton("Test Connection")
        self.test_conn_btn.clicked.connect(self._test_connection)
        self.dns_check_btn = QPushButton("Check Domain DNS (SPF/DMARC)")
        self.dns_check_btn.clicked.connect(self._check_domain_dns)
        self.sig_btn = QPushButton("Create / Edit Signature")
        self.sig_btn.clicked.connect(self._edit_signature)
        self.save_acc_btn = QPushButton("Save Account")
        self.save_acc_btn.setObjectName("PrimaryButton")
        self.save_acc_btn.clicked.connect(self._save_account)
        self.test_status_label = QLabel("")
        self.test_status_label.setWordWrap(True)
        action_row.addWidget(self.test_conn_btn)
        action_row.addWidget(self.dns_check_btn)
        action_row.addWidget(self.sig_btn)
        action_row.addWidget(self.save_acc_btn)
        action_row.addWidget(self.test_status_label, 1)
        acc_layout.addLayout(action_row)

        layout.addWidget(accounts_box)

        # --- Section 2: Appearance & Notifications ---
        prefs_box = QGroupBox("Appearance, Sync & Notifications")
        prefs_form = QFormLayout(prefs_box)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("System-Adaptive (Windows Light/Dark)", "system")
        self.theme_combo.addItem("Light (Gmail-like)", "light")
        self.theme_combo.addItem("Dark", "dark")
        self.theme_combo.currentIndexChanged.connect(
            lambda: self.theme_changed.emit(str(self.theme_combo.currentData()))
        )
        prefs_form.addRow("UI Theme:", self.theme_combo)

        self.sync_interval_spin = QSpinBox()
        self.sync_interval_spin.setRange(1, 60)
        prefs_form.addRow("IMAP Background Sync (minutes):", self.sync_interval_spin)

        self.notify_mail_check = QCheckBox("Show Windows notification when new mail arrives")
        prefs_form.addRow("", self.notify_mail_check)

        self.notify_delivery_check = QCheckBox(
            "Show Windows notification for campaign delivery completion / pauses"
        )
        prefs_form.addRow("", self.notify_delivery_check)

        layout.addWidget(prefs_box)

        # --- Section 2b: AI & Writing Assistant ---
        ai_box = QGroupBox("AI & Writing Assistant")
        ai_form = QFormLayout(ai_box)

        self.spellcheck_check = QCheckBox(
            "Enable automatic misspelling underline & correction suggestions in Compose"
        )
        ai_form.addRow("", self.spellcheck_check)

        self.ai_enabled_check = QCheckBox("Enable 'Compose Mail with AI' assistant")
        ai_form.addRow("", self.ai_enabled_check)

        self.ai_provider_combo = QComboBox()
        for key, preset in AI_PROVIDER_PRESETS.items():
            self.ai_provider_combo.addItem(preset.label, key)
        self.ai_provider_combo.currentIndexChanged.connect(self._on_ai_provider_changed)
        ai_form.addRow("AI Provider:", self.ai_provider_combo)

        self.ai_base_url_edit = QLineEdit()
        self.ai_base_url_edit.setPlaceholderText("https://api.openai.com/v1")
        ai_form.addRow("API Base URL:", self.ai_base_url_edit)

        self.ai_model_edit = QLineEdit()
        self.ai_model_edit.setPlaceholderText("gpt-4o-mini")
        ai_form.addRow("Model:", self.ai_model_edit)

        self.ai_api_key_edit = QLineEdit()
        self.ai_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_api_key_edit.setPlaceholderText("Enter API Key (stored in Windows Credential Manager)")
        ai_form.addRow("API Key:", self.ai_api_key_edit)

        self.ai_tone_combo = QComboBox()
        for t_key, t_label in AI_TONE_OPTIONS:
            self.ai_tone_combo.addItem(t_label, t_key)
        ai_form.addRow("Default AI Tone:", self.ai_tone_combo)

        ai_test_row = QHBoxLayout()
        self.test_ai_btn = QPushButton("Test AI Connection")
        self.test_ai_btn.clicked.connect(self._test_ai_connection)
        self.ai_status_label = QLabel("")
        self.ai_status_label.setWordWrap(True)
        ai_test_row.addWidget(self.test_ai_btn)
        ai_test_row.addWidget(self.ai_status_label, 1)
        ai_form.addRow(ai_test_row)

        layout.addWidget(ai_box)

        # --- Section 2c: Performance & Memory Optimization ---
        mem_box = QGroupBox("Performance & Memory Optimization")
        mem_form = QFormLayout(mem_box)

        self.memory_mode_combo = QComboBox()
        for mode_key, mode_label in MEMORY_MODE_OPTIONS:
            self.memory_mode_combo.addItem(mode_label, mode_key)
        mem_form.addRow("Memory Mode:", self.memory_mode_combo)

        self.auto_trim_check = QCheckBox(
            "Automatically trim idle memory (WebEngine cache, SQLite page cache, unused dictionary)"
        )
        mem_form.addRow("", self.auto_trim_check)

        self.memory_info_label = QLabel("")
        self.memory_info_label.setWordWrap(True)
        mem_form.addRow("Current Usage:", self.memory_info_label)

        mem_btn_row = QHBoxLayout()
        self.free_mem_btn = QPushButton("Free Memory Now")
        self.free_mem_btn.clicked.connect(self._request_memory_trim)
        self.memory_status_label = QLabel("")
        self.memory_status_label.setWordWrap(True)
        mem_btn_row.addWidget(self.free_mem_btn)
        mem_btn_row.addWidget(self.memory_status_label, 1)
        mem_form.addRow(mem_btn_row)

        layout.addWidget(mem_box)

        # --- Section 3: Updates & Data Safety ---
        update_box = QGroupBox(f"Updates & Local Storage (v{__version__})")
        upd_form = QFormLayout(update_box)

        self.github_repo_edit = QLineEdit()
        self.github_repo_edit.setPlaceholderText("owner/mailblast-desk")
        upd_form.addRow("GitHub Repository:", self.github_repo_edit)

        self.auto_update_check = QCheckBox("Automatically check for updates on startup")
        upd_form.addRow("", self.auto_update_check)

        data_path_label = QLabel(str(get_app_data_dir()))
        data_path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        upd_form.addRow("User Data Folder (Preserved on Update):", data_path_label)

        upd_btn_row = QHBoxLayout()
        self.check_upd_btn = QPushButton("Check for Updates Now")
        self.check_upd_btn.clicked.connect(self._request_update_check)
        self.save_prefs_btn = QPushButton("Save Preferences")
        self.save_prefs_btn.setObjectName("PrimaryButton")
        self.save_prefs_btn.clicked.connect(self._save_preferences)
        self.update_status_label = QLabel("")
        upd_btn_row.addWidget(self.check_upd_btn)
        upd_btn_row.addWidget(self.update_status_label, 1)
        upd_btn_row.addWidget(self.save_prefs_btn)
        upd_form.addRow(upd_btn_row)

        layout.addWidget(update_box)

        # --- Section 4: Unsubscribe / Suppression List ---
        unsub_box = QGroupBox("Global Unsubscribe / Suppression List")
        unsub_layout = QVBoxLayout(unsub_box)

        unsub_add_row = QHBoxLayout()
        self.unsub_email_edit = QLineEdit()
        self.unsub_email_edit.setPlaceholderText("Add email to skip in all future campaigns...")
        unsub_add_btn = QPushButton("Add to Suppression List")
        unsub_add_btn.clicked.connect(self._add_unsubscribed)
        unsub_rem_btn = QPushButton("Remove Selected")
        unsub_rem_btn.clicked.connect(self._remove_unsubscribed)
        unsub_add_row.addWidget(self.unsub_email_edit, 1)
        unsub_add_row.addWidget(unsub_add_btn)
        unsub_add_row.addWidget(unsub_rem_btn)
        unsub_layout.addLayout(unsub_add_row)

        self.unsub_table = QTableWidget(0, 3)
        self.unsub_table.setHorizontalHeaderLabels(["Email", "Reason", "Added (UTC)"])
        self.unsub_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.unsub_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.unsub_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.unsub_table.setMinimumHeight(120)
        unsub_layout.addWidget(self.unsub_table)

        self.find_bar = FindReplaceBar(
            [self.accounts_table, self.unsub_table], allow_replace=False, parent=self
        )
        layout.insertWidget(1, self.find_bar)
        find_btn.clicked.connect(lambda: self.find_bar.open_find(show_replace=False))
        find_sc = QShortcut(QKeySequence("Ctrl+F"), self)
        find_sc.activated.connect(lambda: self.find_bar.open_find(show_replace=False))

        layout.addWidget(unsub_box)
        layout.addStretch()

        self._apply_preset()

    def _apply_preset(self) -> None:
        if self._editing_account_id is not None:
            return
        key = self.preset_combo.currentData()
        preset = PROVIDER_PRESETS.get(key)
        if not preset:
            return
        self.smtp_host_edit.setText(preset.smtp_host)
        self.smtp_port_spin.setValue(preset.smtp_port)
        self.smtp_sec_combo.setCurrentText(preset.smtp_security)
        self.imap_host_edit.setText(preset.imap_host)
        self.imap_port_spin.setValue(preset.imap_port)
        self.imap_sec_combo.setCurrentText(preset.imap_security)
        self.daily_limit_spin.setValue(preset.default_daily_limit)
        self.hint_label.setText(preset.auth_hint)

    def refresh_accounts(self) -> None:
        self._load_accounts_table()

    def _load_accounts_table(self) -> None:
        accounts = self.account_repo.list_all()
        self.accounts_table.setRowCount(len(accounts))
        for row_idx, acc in enumerate(accounts):
            items = [
                QTableWidgetItem(acc.label),
                QTableWidgetItem(acc.email),
                QTableWidgetItem(acc.provider_preset),
                QTableWidgetItem(f"{acc.remaining_today}/{acc.daily_limit}"),
                QTableWidgetItem("Yes" if acc.is_default else ""),
            ]
            items[0].setData(Qt.ItemDataRole.UserRole, acc.id)
            for col_idx, item in enumerate(items):
                self.accounts_table.setItem(row_idx, col_idx, item)

    def _on_table_selection(self) -> None:
        selected = self.accounts_table.selectedItems()
        if not selected:
            return
        account_id = selected[0].data(Qt.ItemDataRole.UserRole)
        if account_id is None:
            return
        acc = self.account_repo.get_by_id(int(account_id))
        if not acc:
            return

        self._editing_account_id = acc.id
        idx = self.preset_combo.findData(acc.provider_preset)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.label_edit.setText(acc.label)
        self.display_name_edit.setText(acc.display_name)
        self.email_edit.setText(acc.email)
        self.username_edit.setText(acc.username)
        self.password_edit.setText("")
        self.password_edit.setPlaceholderText("(Stored securely — leave blank to keep existing)")
        self.smtp_host_edit.setText(acc.smtp_host)
        self.smtp_port_spin.setValue(acc.smtp_port)
        self.smtp_sec_combo.setCurrentText(acc.smtp_security)
        self.imap_host_edit.setText(acc.imap_host)
        self.imap_port_spin.setValue(acc.imap_port)
        self.imap_sec_combo.setCurrentText(acc.imap_security)
        self.daily_limit_spin.setValue(acc.daily_limit)
        self.default_acc_check.setChecked(acc.is_default)
        self._editing_signature_html = acc.signature_html

    def _reset_account_form(self) -> None:
        self._editing_account_id = None
        self._editing_signature_html = ""
        self.accounts_table.clearSelection()
        self.label_edit.clear()
        self.display_name_edit.clear()
        self.email_edit.clear()
        self.username_edit.clear()
        self.password_edit.clear()
        self.password_edit.setPlaceholderText("App Password or SMTP/IMAP Password")
        self.default_acc_check.setChecked(False)
        self.test_status_label.clear()
        self._apply_preset()

    def _delete_selected_account(self) -> None:
        selected = self.accounts_table.selectedItems()
        if not selected:
            return
        account_id = selected[0].data(Qt.ItemDataRole.UserRole)
        if account_id is None:
            return
        reply = QMessageBox.question(
            self,
            "Delete Account",
            "Remove this mail account and its stored credentials?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.account_repo.delete(int(account_id))
            self._reset_account_form()
            self._load_accounts_table()

    def _resolve_password_for_form(self) -> str:
        typed = self.password_edit.text()
        if typed:
            return typed
        if self._editing_account_id is not None:
            return get_account_secret(self._editing_account_id) or ""
        return ""

    def _test_connection(self) -> None:
        username = self.username_edit.text().strip() or self.email_edit.text().strip()
        password = self._resolve_password_for_form()
        if not username or not password:
            self.test_status_label.setText("Enter username and password/App Password first.")
            return

        self.test_conn_btn.setEnabled(False)
        self.test_status_label.setText("Testing SMTP & IMAP connections...")
        self._test_thread = _ConnectionTestThread(
            {
                "smtp_host": self.smtp_host_edit.text().strip(),
                "smtp_port": self.smtp_port_spin.value(),
                "smtp_security": self.smtp_sec_combo.currentText(),
                "imap_host": self.imap_host_edit.text().strip(),
                "imap_port": self.imap_port_spin.value(),
                "imap_security": self.imap_sec_combo.currentText(),
                "username": username,
                "password": password,
            },
            parent=self,
        )
        self._test_thread.finished_result.connect(self._on_test_finished)
        self._test_thread.start()

    def _on_test_finished(self, result: ConnectionTestResult) -> None:
        self.test_conn_btn.setEnabled(True)
        self.test_status_label.setText(
            f"SMTP: {result.smtp_message}\nIMAP: {result.imap_message}"
        )

    def _edit_signature(self) -> None:
        dlg = SignatureDialog(self._editing_signature_html, parent=self)
        if dlg.exec() == SignatureDialog.DialogCode.Accepted:
            self._editing_signature_html = dlg.signature_html()
            if self._editing_account_id is not None:
                self.account_repo.update_signature(
                    self._editing_account_id, self._editing_signature_html
                )
            self.test_status_label.setText("Signature updated.")

    def _check_domain_dns(self) -> None:
        email = self.email_edit.text().strip()
        if not email or "@" not in email:
            self.test_status_label.setText("Enter an Email Address first to check its DNS.")
            return
        rep = check_domain_deliverability(email)
        QMessageBox.information(self, "Domain Deliverability (MX / SPF / DMARC)", rep.summary_text)

    def _save_account(self) -> None:
        email = self.email_edit.text().strip()
        label = self.label_edit.text().strip() or email
        display_name = self.display_name_edit.text().strip() or label
        username = self.username_edit.text().strip() or email
        password = self.password_edit.text()

        if not email or not self.smtp_host_edit.text().strip():
            QMessageBox.warning(self, "Missing Fields", "Email and SMTP host are required.")
            return
        if self._editing_account_id is None and not password:
            QMessageBox.warning(
                self, "Missing Password", "Please enter a password or App Password."
            )
            return

        acc = Account(
            id=self._editing_account_id,
            label=label,
            display_name=display_name,
            email=email,
            username=username,
            provider_preset=str(self.preset_combo.currentData()),
            smtp_host=self.smtp_host_edit.text().strip(),
            smtp_port=self.smtp_port_spin.value(),
            smtp_security=self.smtp_sec_combo.currentText(),
            imap_host=self.imap_host_edit.text().strip(),
            imap_port=self.imap_port_spin.value(),
            imap_security=self.imap_sec_combo.currentText(),
            daily_limit=self.daily_limit_spin.value(),
            is_default=self.default_acc_check.isChecked(),
            signature_html=self._editing_signature_html,
        )
        try:
            saved = self.account_repo.save(acc, secret=password if password else None)
        except sqlite3.IntegrityError:
            QMessageBox.warning(
                self,
                "Duplicate Account",
                f"An account with email '{email}' already exists. Select it from the table above to update it.",
            )
            return
        self._editing_account_id = saved.id
        self._load_accounts_table()
        self.test_status_label.setText(f"Saved account '{saved.label}'.")
        if saved.id is not None:
            self.account_saved.emit(saved.id)

    def _on_ai_provider_changed(self) -> None:
        key = str(self.ai_provider_combo.currentData() or "openai")
        preset = AI_PROVIDER_PRESETS.get(key)
        if preset:
            self.ai_base_url_edit.setText(preset.base_url)
            self.ai_model_edit.setText(preset.default_model)
        existing_key = get_ai_api_key(key)
        self.ai_api_key_edit.clear()
        if existing_key:
            self.ai_api_key_edit.setPlaceholderText("(Stored securely — leave blank to keep existing)")
        elif preset and not preset.requires_key:
            self.ai_api_key_edit.setPlaceholderText("(Optional for local/custom endpoint)")
        else:
            self.ai_api_key_edit.setPlaceholderText("Enter API Key (stored in Windows Credential Manager)")

    def _test_ai_connection(self) -> None:
        provider = str(self.ai_provider_combo.currentData() or "openai")
        typed_key = self.ai_api_key_edit.text().strip()
        api_key = typed_key or (get_ai_api_key(provider) or "")
        self.test_ai_btn.setEnabled(False)
        self.ai_status_label.setText("Testing AI connection...")
        self._ai_test_thread = _AiTestThread(
            provider=provider,
            base_url=self.ai_base_url_edit.text().strip(),
            model=self.ai_model_edit.text().strip(),
            api_key=api_key,
            parent=self,
        )
        self._ai_test_thread.finished_result.connect(self._on_ai_test_finished)
        self._ai_test_thread.start()

    def _on_ai_test_finished(self, ok: bool, message: str) -> None:
        self.test_ai_btn.setEnabled(True)
        self.ai_status_label.setText(("OK: " if ok else "Error: ") + message)

    def _load_preferences(self) -> None:
        self.theme_combo.blockSignals(True)
        idx = self.theme_combo.findData(self.settings.theme)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        self.theme_combo.blockSignals(False)
        self.sync_interval_spin.setValue(self.settings.imap_sync_interval_minutes)
        self.notify_mail_check.setChecked(self.settings.notify_new_mail)
        self.notify_delivery_check.setChecked(self.settings.notify_delivery_events)
        self.github_repo_edit.setText(self.settings.github_repo)
        self.auto_update_check.setChecked(self.settings.auto_check_updates)

        self.spellcheck_check.setChecked(self.settings.spellcheck_enabled)
        self.ai_enabled_check.setChecked(self.settings.ai_enabled)
        self.ai_provider_combo.blockSignals(True)
        p_idx = self.ai_provider_combo.findData(self.settings.ai_provider)
        if p_idx >= 0:
            self.ai_provider_combo.setCurrentIndex(p_idx)
        self.ai_provider_combo.blockSignals(False)
        preset = AI_PROVIDER_PRESETS.get(self.settings.ai_provider)
        self.ai_base_url_edit.setText(
            self.settings.ai_base_url or (preset.base_url if preset else "")
        )
        self.ai_model_edit.setText(
            self.settings.ai_model or (preset.default_model if preset else "")
        )
        t_idx = self.ai_tone_combo.findData(self.settings.ai_default_tone)
        if t_idx >= 0:
            self.ai_tone_combo.setCurrentIndex(t_idx)
        if get_ai_api_key(self.settings.ai_provider):
            self.ai_api_key_edit.setPlaceholderText("(Stored securely — leave blank to keep existing)")

        self.memory_mode_combo.blockSignals(True)
        m_idx = self.memory_mode_combo.findData(self.settings.memory_mode)
        if m_idx >= 0:
            self.memory_mode_combo.setCurrentIndex(m_idx)
        self.memory_mode_combo.blockSignals(False)
        self.auto_trim_check.setChecked(self.settings.auto_trim_memory)
        self.refresh_memory_stats()

    def refresh_memory_stats(self) -> None:
        ram_mb = get_system_total_ram_mb()
        rss_mb = get_process_memory_mb()
        budget = compute_memory_budget(
            str(self.memory_mode_combo.currentData() or self.settings.memory_mode),
            system_ram_mb=ram_mb,
        )
        ram_txt = f"{ram_mb / 1024:.1f} GB" if ram_mb else "Unknown"
        rss_txt = f"{rss_mb:.1f} MB" if rss_mb is not None else "Unknown"
        self.memory_info_label.setText(
            f"App RSS: {rss_txt} | Device RAM: {ram_txt} | "
            f"Active Profile: {budget.effective_mode.replace('_', ' ').title()} "
            f"(Inbox limit: {budget.inbox_page_limit} msgs)"
        )

    def _request_memory_trim(self) -> None:
        self.memory_status_label.setText("Trimming idle memory...")
        self.memory_trim_requested.emit()

    def set_memory_status(self, message: str) -> None:
        self.memory_status_label.setText(message)
        self.refresh_memory_stats()

    def _save_preferences(self) -> None:
        new_theme = str(self.theme_combo.currentData())
        self.settings.theme = new_theme
        self.settings.imap_sync_interval_minutes = self.sync_interval_spin.value()
        self.settings.notify_new_mail = self.notify_mail_check.isChecked()
        self.settings.notify_delivery_events = self.notify_delivery_check.isChecked()
        self.settings.github_repo = self.github_repo_edit.text().strip()
        self.settings.auto_check_updates = self.auto_update_check.isChecked()

        self.settings.spellcheck_enabled = self.spellcheck_check.isChecked()
        self.settings.ai_enabled = self.ai_enabled_check.isChecked()
        ai_provider = str(self.ai_provider_combo.currentData() or "openai")
        self.settings.ai_provider = ai_provider
        self.settings.ai_base_url = self.ai_base_url_edit.text().strip()
        self.settings.ai_model = self.ai_model_edit.text().strip()
        self.settings.ai_default_tone = str(self.ai_tone_combo.currentData() or "professional")
        self.settings.memory_mode = str(self.memory_mode_combo.currentData() or "auto")
        self.settings.auto_trim_memory = self.auto_trim_check.isChecked()
        typed_ai_key = self.ai_api_key_edit.text().strip()
        if typed_ai_key:
            save_ai_api_key(ai_provider, typed_ai_key)
            self.ai_api_key_edit.clear()
            self.ai_api_key_edit.setPlaceholderText("(Stored securely — leave blank to keep existing)")

        self.settings.save()

        self.theme_changed.emit(new_theme)
        self.settings_saved.emit(self.settings)
        QMessageBox.information(self, "Preferences Saved", "Settings updated.")

    def _request_update_check(self) -> None:
        repo = self.github_repo_edit.text().strip()
        if not repo or "/" not in repo:
            self.update_status_label.setText("Enter a valid GitHub repo (owner/repo) first.")
            return
        self.update_status_label.setText("Checking GitHub Releases...")
        self.check_updates_requested.emit(repo)

    def set_update_status(self, message: str) -> None:
        self.update_status_label.setText(message)

    def _load_unsubscribed_table(self) -> None:
        rows = self.campaign_repo.list_unsubscribed()
        self.unsub_table.setRowCount(len(rows))
        for r_idx, (_uid, email, reason, created_at) in enumerate(rows):
            self.unsub_table.setItem(r_idx, 0, QTableWidgetItem(email))
            self.unsub_table.setItem(r_idx, 1, QTableWidgetItem(reason))
            self.unsub_table.setItem(r_idx, 2, QTableWidgetItem(created_at[:19]))

    def _add_unsubscribed(self) -> None:
        email = self.unsub_email_edit.text().strip()
        if not email or "@" not in email:
            return
        self.campaign_repo.add_unsubscribed(email, reason="Manual")
        self.unsub_email_edit.clear()
        self._load_unsubscribed_table()

    def _remove_unsubscribed(self) -> None:
        selected = self.unsub_table.selectedItems()
        if not selected:
            return
        email = selected[0].text()
        self.campaign_repo.remove_unsubscribed(email)
        self._load_unsubscribed_table()

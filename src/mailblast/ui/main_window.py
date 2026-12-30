"""Main application window with sidebar navigation, tray notifications, and updater prompt."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from mailblast import APP_NAME, __version__
from mailblast.config.settings import AppSettings
from mailblast.core.memory_optimizer import (
    compute_memory_budget,
    configure_webengine_profile,
    trim_process_memory,
)
from mailblast.core.updater import ReleaseInfo, cleanup_update_temp, launch_installer_and_exit
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import AccountRepository
from mailblast.db.repositories.campaign_repo import CampaignRepository
from mailblast.db.repositories.template_repo import TemplateRepository
from mailblast.ui.theme_manager import apply_theme
from mailblast.ui.views.calendar_view import CalendarView
from mailblast.ui.views.campaigns_view import CampaignsView
from mailblast.ui.views.inbox_view import InboxView
from mailblast.ui.views.settings_view import SettingsView
from mailblast.ui.views.templates_view import TemplatesView
from mailblast.workers.imap_worker import ImapSyncWorker
from mailblast.workers.update_worker import UpdateCheckWorker


class _ToastPopup(QWidget):
    """Non-blocking bottom-right in-app notification popup."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "background-color: #0B57D0; color: #FFFFFF; border-radius: 10px; padding: 10px 14px;"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        self.title_lbl = QLabel("")
        self.title_lbl.setStyleSheet("font-weight: 700; font-size: 13px; color: #FFFFFF; background: transparent;")
        self.body_lbl = QLabel("")
        self.body_lbl.setWordWrap(True)
        self.body_lbl.setStyleSheet("font-size: 12px; color: #E8F0FE; background: transparent;")
        layout.addWidget(self.title_lbl)
        layout.addWidget(self.body_lbl)
        self.hide()

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_toast(self, title: str, message: str, duration_ms: int = 5000) -> None:
        self.title_lbl.setText(title)
        self.body_lbl.setText(message)
        self.adjustSize()
        pw = self.parentWidget()
        if pw is not None:
            w = min(360, max(260, self.sizeHint().width()))
            self.setFixedWidth(w)
            self.adjustSize()
            x = max(16, pw.width() - self.width() - 20)
            y = max(16, pw.height() - self.height() - 20)
            self.move(x, y)
        self.show()
        self.raise_()
        self._hide_timer.start(duration_ms)


class _PlaceholderView(QWidget):
    def __init__(self, title: str, subtitle: str, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl = QLabel(title)
        lbl.setStyleSheet("font-size: 20px; font-weight: 700;")
        sub = QLabel(subtitle)
        sub.setWordWrap(True)
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(lbl, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(sub, alignment=Qt.AlignmentFlag.AlignCenter)


class MainWindow(QMainWindow):
    """Primary shell for MailBlast Desk."""

    def __init__(self, db: Database, settings: AppSettings) -> None:
        super().__init__()
        self.db = db
        self.settings = settings
        self.account_repo = AccountRepository(db)
        self.template_repo = TemplateRepository(db)
        self.campaign_repo = CampaignRepository(db)
        self.campaign_repo.recover_in_flight_sending()
        self._update_worker: UpdateCheckWorker | None = None
        self._imap_worker: ImapSyncWorker | None = None
        self._manual_sync_active = False
        self._force_quit = False
        self._sync_errors: list[str] = []
        self._memory_budget = compute_memory_budget(self.settings.memory_mode)
        configure_webengine_profile(self._memory_budget)

        self.setWindowTitle(f"{APP_NAME} v{__version__}")
        self.setMinimumSize(760, 480)
        self._apply_compact_centered_geometry()

        self._setup_tray()
        self._build_ui()
        self._toast = _ToastPopup(self)
        self._setup_imap_timer()
        self._setup_scheduler_timer()
        self._setup_memory_trim_timer()

        cleanup_update_temp()
        if self.settings.auto_check_updates and self.settings.github_repo:
            self.start_update_check(self.settings.github_repo, silent_if_current=True)

    def _apply_compact_centered_geometry(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(920, 580)
            return
        avail = screen.availableGeometry()
        target_w = min(940, int(avail.width() * 0.82))
        target_h = min(600, int(avail.height() * 0.82))
        self.resize(max(760, target_w), max(480, target_h))
        frame = self.frameGeometry()
        frame.moveCenter(avail.center())
        self.move(frame.topLeft())

    def _resolve_app_icon(self) -> QIcon:
        meipass = getattr(sys, "_MEIPASS", None)
        roots = [Path(meipass)] if meipass else []
        roots.append(Path(__file__).resolve().parents[3])
        roots.append(Path(__file__).resolve().parents[2])
        for root in roots:
            for name in ("mailblast.ico", "mailblast.png"):
                p = root / "assets" / "icons" / name
                if p.is_file():
                    return QIcon(str(p))
        return self.style().standardIcon(QStyle.StandardPixmap.SP_DesktopIcon)

    def _setup_tray(self) -> None:
        icon = self._resolve_app_icon()
        self.setWindowIcon(icon)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu(self)
        show_act = QAction("Open MailBlast Desk", self)
        show_act.triggered.connect(self._restore_from_tray)
        quit_act = QAction("Exit", self)
        quit_act.triggered.connect(self._quit_app)
        menu.addAction(show_act)
        menu.addSeparator()
        menu.addAction(quit_act)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _quit_app(self) -> None:
        self._force_quit = True
        self.close()
        QApplication.quit()

    def notify_new_mail(self, count: int, preview: str) -> None:
        if not self.settings.notify_new_mail:
            return
        title = f"{count} New Email{'s' if count != 1 else ''}"
        self.tray.showMessage(title, preview, QSystemTrayIcon.MessageIcon.Information, 5000)
        self._toast.show_toast(title, preview)

    def notify_delivery_event(self, title: str, detail: str) -> None:
        if not self.settings.notify_delivery_events:
            return
        self.tray.showMessage(title, detail, QSystemTrayIcon.MessageIcon.Information, 6000)
        self._toast.show_toast(title, detail)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sidebar
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(220)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(10, 12, 10, 12)
        sb_layout.setSpacing(6)

        title = QLabel(APP_NAME)
        title.setObjectName("SidebarTitle")
        sb_layout.addWidget(title)

        self.global_search_edit = QLineEdit()
        self.global_search_edit.setPlaceholderText("Global mail search...")
        self.global_search_edit.returnPressed.connect(self._run_global_search)
        sb_layout.addWidget(self.global_search_edit)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        self.stack = QStackedWidget()

        self.inbox_view = InboxView(self.db, page_limit=self._memory_budget.inbox_page_limit)
        self.inbox_view.sync_requested.connect(
            lambda: self.start_imap_sync(
                account_id=self.inbox_view.selected_account_id(),
                fetch_older=True,
                manual=True,
            )
        )
        self.inbox_view.resync_requested.connect(
            lambda: self.start_imap_sync(
                account_id=self.inbox_view.selected_account_id(),
                fetch_older=True,
                resync_existing=True,
                manual=True,
            )
        )
        self.templates_view = TemplatesView(self.template_repo)
        self.campaigns_view = CampaignsView(self.db)
        self.campaigns_view.delivery_notification.connect(self.notify_delivery_event)
        self.templates_view.use_template_requested.connect(self._open_campaign_with_template)
        self.calendar_view = CalendarView(self.db)
        self.settings_view = SettingsView(self.account_repo, self.settings)
        self.settings_view.theme_changed.connect(self._on_theme_changed)
        self.settings_view.settings_saved.connect(self._on_settings_saved)
        self.settings_view.account_saved.connect(self._on_account_saved)
        self.settings_view.check_updates_requested.connect(
            lambda repo: self.start_update_check(repo, silent_if_current=False)
        )
        self.settings_view.memory_trim_requested.connect(self._on_manual_memory_trim)

        # Collapsible Inbox Dropdown
        self.inbox_toggle_btn = QPushButton("Inbox ▸")
        self.inbox_toggle_btn.setObjectName("NavButton")
        self.inbox_toggle_btn.clicked.connect(self._toggle_inbox_dropdown)
        sb_layout.addWidget(self.inbox_toggle_btn)

        self.inbox_dropdown = QWidget()
        dd_layout = QVBoxLayout(self.inbox_dropdown)
        dd_layout.setContentsMargins(0, 0, 0, 0)
        dd_layout.setSpacing(2)
        self._folder_buttons: dict[str, QPushButton] = {}
        for folder_label, role in InboxView.FOLDERS:
            sub_btn = QPushButton(folder_label)
            sub_btn.setObjectName("SubNavButton")
            sub_btn.setCheckable(True)
            sub_btn.setProperty("folder_role", role)
            self.nav_group.addButton(sub_btn, 0)
            dd_layout.addWidget(sub_btn)
            self._folder_buttons[role] = sub_btn
        self.inbox_dropdown.hide()
        sb_layout.addWidget(self.inbox_dropdown)

        self.stack.addWidget(self.inbox_view)       # 0
        self.stack.addWidget(self.templates_view)   # 1
        self.stack.addWidget(self.campaigns_view)   # 2
        self.stack.addWidget(self.calendar_view)    # 3
        self.stack.addWidget(self.settings_view)    # 4

        tpl_btn = QPushButton("Templates")
        tpl_btn.setObjectName("NavButton")
        tpl_btn.setCheckable(True)
        self.nav_group.addButton(tpl_btn, 1)
        sb_layout.addWidget(tpl_btn)

        # Collapsible Bulk Campaigns Dropdown
        self.camp_toggle_btn = QPushButton("Bulk Campaigns ▸")
        self.camp_toggle_btn.setObjectName("NavButton")
        self.camp_toggle_btn.clicked.connect(self._toggle_campaigns_dropdown)
        sb_layout.addWidget(self.camp_toggle_btn)

        self.camp_dropdown = QWidget()
        cdd_layout = QVBoxLayout(self.camp_dropdown)
        cdd_layout.setContentsMargins(0, 0, 0, 0)
        cdd_layout.setSpacing(2)
        self._camp_mode_buttons: dict[str, QPushButton] = {}
        for mode_label, mode_key in CampaignsView.CAMPAIGN_MODES:
            csub = QPushButton(mode_label)
            csub.setObjectName("SubNavButton")
            csub.setCheckable(True)
            csub.setProperty("campaign_mode", mode_key)
            self.nav_group.addButton(csub, 2)
            cdd_layout.addWidget(csub)
            self._camp_mode_buttons[mode_key] = csub
        self.camp_dropdown.hide()
        sb_layout.addWidget(self.camp_dropdown)

        cal_btn = QPushButton("Calendar")
        cal_btn.setObjectName("NavButton")
        cal_btn.setCheckable(True)
        self.nav_group.addButton(cal_btn, 3)
        sb_layout.addWidget(cal_btn)

        set_btn = QPushButton("Settings & Accounts")
        set_btn.setObjectName("NavButton")
        set_btn.setCheckable(True)
        set_btn.setChecked(True)
        self.nav_group.addButton(set_btn, 4)
        sb_layout.addWidget(set_btn)

        self.stack.setCurrentIndex(4)
        self.nav_group.buttonClicked.connect(self._on_nav_button_clicked)

        sb_layout.addStretch()
        ver_lbl = QLabel(f"v{__version__}")
        ver_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sb_layout.addWidget(ver_lbl)

        root.addWidget(sidebar)
        root.addWidget(self.stack, 1)

    def _setup_imap_timer(self) -> None:
        self._imap_timer = QTimer(self)
        self._imap_timer.timeout.connect(self.start_imap_sync)
        interval_ms = max(1, self.settings.imap_sync_interval_minutes) * 60 * 1000
        self._imap_timer.start(interval_ms)
        QTimer.singleShot(2000, self.start_imap_sync)

    def _setup_scheduler_timer(self) -> None:
        self._sched_timer = QTimer(self)
        self._sched_timer.timeout.connect(self.campaigns_view.start_scheduled_if_idle)
        self._sched_timer.start(30 * 1000)

    def _setup_memory_trim_timer(self) -> None:
        self._memory_trim_timer = QTimer(self)
        self._memory_trim_timer.timeout.connect(self._on_idle_memory_trim)
        if self.settings.auto_trim_memory:
            self._memory_trim_timer.start(self._memory_budget.idle_trim_seconds * 1000)

    def _trim_idle_memory(self, release_spellcheck: bool = False) -> dict[str, object]:
        if self.stack.currentWidget() is not self.inbox_view:
            self.inbox_view.release_idle_resources()
        if self.stack.currentWidget() is not self.templates_view:
            self.templates_view.release_idle_resources()
        return trim_process_memory(
            db=self.db,
            release_spellcheck=release_spellcheck,
            clear_webengine_cache=True,
            trim_os_working_set=True,
        )

    def _on_idle_memory_trim(self) -> None:
        if self.settings.auto_trim_memory:
            self._trim_idle_memory(release_spellcheck=(self._memory_budget.effective_mode == "low_memory"))

    def _on_manual_memory_trim(self) -> None:
        stats = self._trim_idle_memory(release_spellcheck=True)
        before = stats.get("before_mb")
        after = stats.get("after_mb")
        freed = stats.get("freed_mb")
        if before is not None and after is not None and freed is not None:
            msg = f"Freed {freed:.1f} MB ({before:.1f} MB -> {after:.1f} MB)"
        else:
            msg = f"Trimmed caches (collected {stats.get('gc_collected', 0)} objects)."
        self.settings_view.set_memory_status(msg)

    def start_imap_sync(
        self,
        account_id: int | None = None,
        fetch_older: bool = False,
        resync_existing: bool = False,
        manual: bool = False,
    ) -> None:
        if self._imap_worker and self._imap_worker.isRunning():
            if manual:
                self._toast.show_toast("Sync in Progress", "Already syncing IMAP folders, please wait...")
            return
        self._manual_sync_active = manual
        self._sync_errors = []
        self.inbox_view.set_syncing(True)
        if resync_existing:
            status_msg = "Re-downloading cached mails to restore HTML/CSS..."
        elif fetch_older:
            status_msg = "Syncing new & older IMAP mails..."
        else:
            status_msg = "Checking for new IMAP mails..."
        self.inbox_view.set_sync_status(status_msg)
        self._imap_worker = ImapSyncWorker(
            self.db,
            account_id=account_id,
            fetch_older=fetch_older,
            resync_existing=resync_existing,
            fetch_chunk_size=self._memory_budget.imap_fetch_chunk_size,
            older_batch_size=self._memory_budget.imap_older_batch_size,
            parent=self,
        )
        self._imap_worker.sync_progress.connect(self.inbox_view.set_sync_status)
        self._imap_worker.new_mail_arrived.connect(self.notify_new_mail)
        self._imap_worker.sync_error.connect(self._on_imap_sync_error)
        self._imap_worker.sync_finished.connect(self._on_imap_sync_finished)
        self._imap_worker.start()

    def _on_imap_sync_error(self, err: str) -> None:
        self._sync_errors.append(err)
        self.inbox_view.set_sync_status(f"IMAP sync error: {err}")

    def _on_imap_sync_finished(self, total_new: int) -> None:
        self.inbox_view.set_syncing(False)
        self.inbox_view.refresh_messages()
        if self._sync_errors:
            if self._manual_sync_active:
                QMessageBox.warning(
                    self,
                    "IMAP Sync Error",
                    "\n".join(self._sync_errors),
                )
        else:
            msg = f"Loaded {total_new} message(s)." if total_new > 0 else "Inbox is up to date."
            self.inbox_view.set_sync_status(f"Synced: {msg}")
            if self._manual_sync_active:
                self._toast.show_toast("Sync Complete", msg)
        self._manual_sync_active = False

    def _run_global_search(self) -> None:
        query = self.global_search_edit.text().strip()
        if not self.inbox_dropdown.isVisible():
            self.inbox_dropdown.setVisible(True)
            self.inbox_toggle_btn.setText("Inbox ▾")
        self.inbox_view.refresh_accounts()
        self.inbox_view.search_all_folders(query)
        self.stack.setCurrentIndex(0)

    def _toggle_inbox_dropdown(self) -> None:
        expanded = not self.inbox_dropdown.isVisible()
        self.inbox_dropdown.setVisible(expanded)
        self.inbox_toggle_btn.setText("Inbox ▾" if expanded else "Inbox ▸")
        if expanded:
            # Also open Inbox view on the currently checked folder (default: inbox)
            checked = self.nav_group.checkedButton()
            role = checked.property("folder_role") if checked else None
            if not role:
                inbox_btn = self._folder_buttons.get("inbox")
                if inbox_btn:
                    inbox_btn.setChecked(True)
                role = "inbox"
            self.inbox_view.refresh_accounts()
            self.inbox_view.set_folder_role(str(role))
            self.stack.setCurrentIndex(0)

    def _toggle_campaigns_dropdown(self) -> None:
        expanded = not self.camp_dropdown.isVisible()
        self.camp_dropdown.setVisible(expanded)
        self.camp_toggle_btn.setText("Bulk Campaigns ▾" if expanded else "Bulk Campaigns ▸")
        if expanded:
            checked = self.nav_group.checkedButton()
            mode = checked.property("campaign_mode") if checked else None
            if not mode:
                default_btn = self._camp_mode_buttons.get("all")
                if default_btn:
                    default_btn.setChecked(True)
                mode = "all"
            self.campaigns_view.refresh_pickers()
            self.campaigns_view.set_view_mode(str(mode))
            self.stack.setCurrentIndex(2)

    def _on_nav_button_clicked(self, btn: QPushButton) -> None:
        idx = self.nav_group.id(btn)
        self.stack.setCurrentIndex(idx)
        if idx == 0:
            role = str(btn.property("folder_role") or "inbox")
            self.inbox_view.refresh_accounts()
            self.inbox_view.set_folder_role(role)
        elif idx == 2:
            mode = str(btn.property("campaign_mode") or "all")
            self.campaigns_view.refresh_pickers()
            self.campaigns_view.set_view_mode(mode)
        elif idx == 3:
            self.calendar_view.refresh_calendar()
        elif idx == 4:
            self.settings_view.refresh_accounts()
            self.settings_view.refresh_memory_stats()

    def _open_campaign_with_template(self, template_id: int) -> None:
        if not self.camp_dropdown.isVisible():
            self.camp_dropdown.setVisible(True)
            self.camp_toggle_btn.setText("Bulk Campaigns ▾")
        btn = self._camp_mode_buttons.get("all")
        if btn:
            btn.setChecked(True)
        self.campaigns_view.set_view_mode("all")
        self.stack.setCurrentIndex(2)
        self.campaigns_view.select_template(template_id)

    def _on_theme_changed(self, theme_mode: str) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, theme_mode)

    def _on_settings_saved(self, settings: AppSettings) -> None:
        interval_ms = max(1, settings.imap_sync_interval_minutes) * 60 * 1000
        self._imap_timer.setInterval(interval_ms)
        self._memory_budget = compute_memory_budget(settings.memory_mode)
        configure_webengine_profile(self._memory_budget)
        self.inbox_view.set_page_limit(self._memory_budget.inbox_page_limit)
        if settings.auto_trim_memory:
            self._memory_trim_timer.start(self._memory_budget.idle_trim_seconds * 1000)
        else:
            self._memory_trim_timer.stop()
        self.settings_view.refresh_memory_stats()

    def _on_account_saved(self, account_id: int) -> None:
        self.inbox_view.refresh_accounts()
        self.campaigns_view.refresh_pickers()
        self.start_imap_sync(account_id=account_id, fetch_older=True, manual=False)

    def closeEvent(self, event) -> None:
        sending_active = bool(
            self.campaigns_view._active_worker and self.campaigns_view._active_worker.isRunning()
        )
        if not self._force_quit and sending_active:
            event.ignore()
            self.hide()
            self._trim_idle_memory(release_spellcheck=True)
            self.tray.showMessage(
                "Sending in Background",
                "MailBlast Desk minimized to system tray and is still sending. Click the tray icon to reopen, or right-click -> Exit to stop.",
                QSystemTrayIcon.MessageIcon.Information,
                5000,
            )
            return
        if sending_active:
            self.campaigns_view._active_worker.request_pause()
            self.campaigns_view._active_worker.wait(3000)
        if self._imap_worker and self._imap_worker.isRunning():
            self._imap_worker.wait(3000)
        if self._update_worker and self._update_worker.isRunning():
            self._update_worker.wait(2000)
        super().closeEvent(event)

    def start_update_check(self, repo: str, silent_if_current: bool = False) -> None:
        if self._update_worker and self._update_worker.isRunning():
            return
        self._update_worker = UpdateCheckWorker(repo, auto_download=True, parent=self)
        self._update_worker.update_available.connect(self._on_update_available)
        if not silent_if_current:
            self._update_worker.up_to_date.connect(
                lambda: self.settings_view.set_update_status(
                    f"You are on the latest version (v{__version__})."
                )
            )
            self._update_worker.check_failed.connect(
                lambda err: self.settings_view.set_update_status(f"Update check failed: {err}")
            )
        self._update_worker.start()

    def _on_update_available(self, release: ReleaseInfo, installer_path: str) -> None:
        self.settings_view.set_update_status(
            f"Update v{release.version} downloaded and ready to install."
        )
        reply = QMessageBox.question(
            self,
            "Update Available",
            (
                f"MailBlast Desk v{release.version} has been downloaded from GitHub.\n\n"
                "Your mail database, accounts, and settings in %LOCALAPPDATA% will be kept safe.\n\n"
                "Install the update and restart now?"
            ),
        )
        if reply == QMessageBox.StandardButton.Yes and installer_path:
            launch_installer_and_exit(Path(installer_path), silent=True)
            QApplication.quit()

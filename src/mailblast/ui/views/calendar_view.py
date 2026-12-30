"""Calendar view for follow-up reminders, notes, and scheduled/sent campaign tracking."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat
from PySide6.QtWidgets import (
    QCalendarWidget,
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
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from mailblast.db.connection import Database
from mailblast.db.repositories.calendar_repo import CalendarRepository
from mailblast.db.repositories.campaign_repo import CampaignRepository


class CalendarView(QWidget):
    """Interactive calendar showing campaign schedules/history and user reminders."""

    def __init__(self, db: Database, parent=None) -> None:
        super().__init__(parent)
        self.db = db
        self.cal_repo = CalendarRepository(db)
        self.camp_repo = CampaignRepository(db)
        self._build_ui()
        self.refresh_calendar()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)

        # Left: Calendar widget
        left_w = QWidget()
        l_layout = QVBoxLayout(left_w)
        l_layout.setContentsMargins(0, 0, 8, 0)
        l_layout.addWidget(QLabel("<b>MailBlast Calendar</b>"))
        self.calendar = QCalendarWidget()
        self.calendar.setGridVisible(True)
        self.calendar.selectionChanged.connect(self._on_date_selected)
        l_layout.addWidget(self.calendar, 1)

        today_btn = QPushButton("Jump to Today")
        today_btn.clicked.connect(lambda: self.calendar.setSelectedDate(QDate.currentDate()))
        l_layout.addWidget(today_btn)
        splitter.addWidget(left_w)

        # Right: Selected Date Details & Add Reminder
        right_w = QWidget()
        r_layout = QVBoxLayout(right_w)
        r_layout.setContentsMargins(8, 0, 0, 0)
        r_layout.setSpacing(10)

        self.date_hdr = QLabel("")
        self.date_hdr.setStyleSheet("font-size: 15px; font-weight: 700;")
        r_layout.addWidget(self.date_hdr)

        add_box = QGroupBox("Add Reminder / Follow-up")
        form = QFormLayout(add_box)
        row_top = QHBoxLayout()
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("e.g. Follow up with Acme Corp RFQ")
        self.time_edit = QLineEdit()
        self.time_edit.setPlaceholderText("10:30")
        self.time_edit.setFixedWidth(80)
        row_top.addWidget(self.title_edit, 1)
        row_top.addWidget(QLabel("Time:"))
        row_top.addWidget(self.time_edit)
        form.addRow("Title:", row_top)

        self.notes_edit = QTextEdit()
        self.notes_edit.setMaximumHeight(64)
        self.notes_edit.setPlaceholderText("Optional notes...")
        form.addRow("Notes:", self.notes_edit)

        add_btn = QPushButton("Add Reminder")
        add_btn.setObjectName("PrimaryButton")
        add_btn.clicked.connect(self._add_event)
        form.addRow("", add_btn)
        r_layout.addWidget(add_box)

        r_layout.addWidget(QLabel("Reminders & Notes on Selected Date"))
        self.events_table = QTableWidget(0, 3)
        self.events_table.setHorizontalHeaderLabels(["Time", "Title", "Notes"])
        self.events_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.events_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.events_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        r_layout.addWidget(self.events_table, 1)

        del_row = QHBoxLayout()
        del_row.addStretch()
        del_btn = QPushButton("Delete Selected Reminder")
        del_btn.clicked.connect(self._delete_selected_event)
        del_row.addWidget(del_btn)
        r_layout.addLayout(del_row)

        r_layout.addWidget(QLabel("Bulk Campaigns on Selected Date"))
        self.camps_table = QTableWidget(0, 4)
        self.camps_table.setHorizontalHeaderLabels(["Campaign", "Status", "Sent", "Total"])
        self.camps_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.camps_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        r_layout.addWidget(self.camps_table, 1)

        splitter.addWidget(right_w)
        splitter.setSizes([420, 520])

    def _selected_iso_date(self) -> str:
        return self.calendar.selectedDate().toString("yyyy-MM-dd")

    def refresh_calendar(self) -> None:
        # Clear previous date formatting
        self.calendar.setDateTextFormat(QDate(), QTextCharFormat())

        highlight_fmt = QTextCharFormat()
        highlight_fmt.setFontWeight(QFont.Weight.Bold)
        highlight_fmt.setForeground(QColor("#0B57D0"))
        highlight_fmt.setBackground(QColor("#E8F0FE"))

        dates_to_mark = set(self.cal_repo.list_dates_with_events())
        for camp in self.camp_repo.list_campaigns():
            for ts in (camp.scheduled_at, camp.started_at, camp.completed_at, camp.created_at):
                if ts and len(ts) >= 10:
                    dates_to_mark.add(ts[:10])

        for ds in dates_to_mark:
            try:
                dt = datetime.strptime(ds, "%Y-%m-%d")
                qd = QDate(dt.year, dt.month, dt.day)
                self.calendar.setDateTextFormat(qd, highlight_fmt)
            except Exception:
                continue

        self._on_date_selected()

    def _on_date_selected(self) -> None:
        ds = self._selected_iso_date()
        self.date_hdr.setText(f"Schedule & Reminders — {ds}")

        events = self.cal_repo.list_by_date(ds)
        self.events_table.setRowCount(len(events))
        for r_idx, ev in enumerate(events):
            t_item = QTableWidgetItem(ev.event_time or "—")
            t_item.setData(Qt.ItemDataRole.UserRole, ev.id)
            self.events_table.setItem(r_idx, 0, t_item)
            self.events_table.setItem(r_idx, 1, QTableWidgetItem(ev.title))
            self.events_table.setItem(r_idx, 2, QTableWidgetItem(ev.notes))

        day_camps = []
        for camp in self.camp_repo.list_campaigns():
            camp_dates = {
                (ts or "")[:10]
                for ts in (camp.scheduled_at, camp.started_at, camp.completed_at, camp.created_at)
                if ts
            }
            if ds in camp_dates:
                day_camps.append(camp)

        self.camps_table.setRowCount(len(day_camps))
        for r_idx, camp in enumerate(day_camps):
            stats = self.camp_repo.get_stats(camp.id) if camp.id else None
            self.camps_table.setItem(r_idx, 0, QTableWidgetItem(camp.name))
            self.camps_table.setItem(r_idx, 1, QTableWidgetItem(camp.status))
            self.camps_table.setItem(r_idx, 2, QTableWidgetItem(str(stats.sent if stats else 0)))
            self.camps_table.setItem(r_idx, 3, QTableWidgetItem(str(stats.total if stats else 0)))

    def _add_event(self) -> None:
        title = self.title_edit.text().strip()
        if not title:
            QMessageBox.warning(self, "Missing Title", "Enter a reminder title.")
            return
        self.cal_repo.add_event(
            event_date=self._selected_iso_date(),
            title=title,
            event_time=self.time_edit.text().strip(),
            notes=self.notes_edit.toPlainText().strip(),
        )
        self.title_edit.clear()
        self.time_edit.clear()
        self.notes_edit.clear()
        self.refresh_calendar()

    def _delete_selected_event(self) -> None:
        items = self.events_table.selectedItems()
        if not items:
            return
        ev_id = items[0].data(Qt.ItemDataRole.UserRole)
        if ev_id is not None:
            self.cal_repo.delete_event(int(ev_id))
            self.refresh_calendar()

"""Template Manager view with HTML editor, placeholder detection, and live preview."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from mailblast.core.templating import extract_placeholders, render_template_string
from mailblast.db.repositories.template_repo import Template, TemplateRepository
from mailblast.ui.widgets.find_replace_bar import FindReplaceBar


class TemplatesView(QWidget):
    """Create, edit, preview, and select HTML email templates."""

    templates_updated = Signal()
    use_template_requested = Signal(int)  # template_id

    def __init__(self, template_repo: TemplateRepository, parent=None) -> None:
        super().__init__(parent)
        self.template_repo = template_repo
        self._editing_id: int | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(250)
        self._preview_timer.timeout.connect(self._update_preview)
        self._build_ui()
        self._refresh_list()
        self._update_preview()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # Left column: Saved Templates list
        left = QWidget()
        left.setFixedWidth(240)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("Saved Templates"))

        self.tpl_list = QListWidget()
        self.tpl_list.itemSelectionChanged.connect(self._on_select)
        left_layout.addWidget(self.tpl_list, 1)

        btn_row = QHBoxLayout()
        new_btn = QPushButton("New")
        new_btn.clicked.connect(self._new_template)
        del_btn = QPushButton("Delete")
        del_btn.clicked.connect(self._delete_selected)
        btn_row.addWidget(new_btn)
        btn_row.addWidget(del_btn)
        left_layout.addLayout(btn_row)

        root.addWidget(left)

        # Right column: Editor + Live Preview
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)

        meta_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Template Name (e.g. Q4 Intro)")
        self.subject_edit = QLineEdit()
        self.subject_edit.setPlaceholderText("Subject: Hello {{Name}} at {{Company}}")
        self.subject_edit.textChanged.connect(self._schedule_preview)
        meta_row.addWidget(self.name_edit, 1)
        meta_row.addWidget(self.subject_edit, 2)
        right_layout.addLayout(meta_row)

        self.placeholders_label = QLabel("Detected placeholders: (none)")
        right_layout.addWidget(self.placeholders_label)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        code_pane = QWidget()
        code_layout = QVBoxLayout(code_pane)
        code_layout.setContentsMargins(0, 0, 4, 0)
        code_layout.setSpacing(4)
        code_lbl = QLabel("HTML Code")
        code_lbl.setStyleSheet("font-weight: 600; font-size: 12px;")
        code_layout.addWidget(code_lbl)

        self.html_edit = QTextEdit()
        code_font = QFont("Consolas", 10)
        code_font.setStyleHint(QFont.StyleHint.Monospace)
        self.html_edit.setFont(code_font)
        self.html_edit.setPlaceholderText(
            "<p>Hi {{Name}},</p>\n<p>Greetings to everyone at {{Company}} in {{City}}!</p>"
        )
        self.html_edit.textChanged.connect(self._schedule_preview)
        code_layout.addWidget(self.html_edit, 1)

        preview_pane = QWidget()
        preview_layout = QVBoxLayout(preview_pane)
        preview_layout.setContentsMargins(4, 0, 0, 0)
        preview_layout.setSpacing(4)
        preview_lbl = QLabel("Live Preview")
        preview_lbl.setStyleSheet("font-weight: 600; font-size: 12px;")
        preview_layout.addWidget(preview_lbl)

        preview_card = QFrame()
        preview_card.setObjectName("ReaderCard")
        pc_layout = QVBoxLayout(preview_card)
        pc_layout.setContentsMargins(6, 6, 6, 6)
        self.preview_web = QWebEngineView()
        self.preview_web.settings().setAttribute(
            QWebEngineSettings.WebAttribute.JavascriptEnabled, False
        )
        self.preview_web.setMinimumWidth(260)
        pc_layout.addWidget(self.preview_web, 1)
        preview_layout.addWidget(preview_card, 1)

        self._preview_splitter = splitter
        splitter.addWidget(code_pane)
        splitter.addWidget(preview_pane)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([450, 450])

        self.find_bar = FindReplaceBar(self.html_edit, allow_replace=True, parent=self)
        right_layout.addWidget(self.find_bar)
        right_layout.addWidget(splitter, 1)

        find_sc = QShortcut(QKeySequence("Ctrl+F"), self)
        find_sc.activated.connect(lambda: self.find_bar.open_find(show_replace=False))
        rep_sc = QShortcut(QKeySequence("Ctrl+H"), self)
        rep_sc.activated.connect(lambda: self.find_bar.open_find(show_replace=True))

        actions = QHBoxLayout()
        find_btn = QPushButton("Find / Replace")
        find_btn.clicked.connect(lambda: self.find_bar.open_find(show_replace=True))
        save_btn = QPushButton("Save Template")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._save_template)

        use_btn = QPushButton("Use in New Campaign")
        use_btn.clicked.connect(self._use_in_campaign)

        actions.addWidget(find_btn)
        actions.addStretch()
        actions.addWidget(use_btn)
        actions.addWidget(save_btn)
        right_layout.addLayout(actions)

        root.addWidget(right, 1)

    def _refresh_list(self) -> None:
        self.tpl_list.clear()
        for tpl in self.template_repo.list_all():
            item = QListWidgetItem(tpl.name)
            item.setData(Qt.ItemDataRole.UserRole, tpl.id)
            self.tpl_list.addItem(item)

    def _on_select(self) -> None:
        items = self.tpl_list.selectedItems()
        if not items:
            return
        tpl_id = items[0].data(Qt.ItemDataRole.UserRole)
        tpl = self.template_repo.get_by_id(int(tpl_id))
        if not tpl:
            return
        self._editing_id = tpl.id
        self.name_edit.setText(tpl.name)
        self.subject_edit.setText(tpl.subject_tpl)
        self.html_edit.setPlainText(tpl.html_body)
        self._update_preview()

    def _new_template(self) -> None:
        self._editing_id = None
        self.tpl_list.clearSelection()
        self.name_edit.clear()
        self.subject_edit.clear()
        self.html_edit.clear()
        self._update_preview()

    def _delete_selected(self) -> None:
        items = self.tpl_list.selectedItems()
        if not items:
            return
        tpl_id = int(items[0].data(Qt.ItemDataRole.UserRole))
        self.template_repo.delete(tpl_id)
        self._new_template()
        self._refresh_list()
        self.templates_updated.emit()

    def _save_template(self) -> None:
        name = self.name_edit.text().strip()
        subject = self.subject_edit.text().strip()
        html = self.html_edit.toPlainText()
        if not name or not subject:
            QMessageBox.warning(self, "Missing Fields", "Template name and subject are required.")
            return
        saved = self.template_repo.save(
            Template(
                id=self._editing_id,
                name=name,
                subject_tpl=subject,
                html_body=html,
            )
        )
        self._editing_id = saved.id
        self._refresh_list()
        self.templates_updated.emit()
        QMessageBox.information(self, "Saved", f"Template '{saved.name}' saved.")

    def _schedule_preview(self) -> None:
        self._preview_timer.start()

    def _use_in_campaign(self) -> None:
        self._save_template()
        if self._editing_id is not None:
            self.use_template_requested.emit(self._editing_id)

    def release_idle_resources(self) -> None:
        """Clear template preview HTML when idle to free WebEngine memory."""
        self.preview_web.setHtml("")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_preview()

    def _update_preview(self) -> None:
        subj = self.subject_edit.text()
        html = self.html_edit.toPlainText()
        keys = extract_placeholders(subj, html)
        self.placeholders_label.setText(
            "Detected placeholders: " + (", ".join(f"{{{{{k}}}}}" for k in keys) if keys else "(none)")
        )
        sample_ctx = {k: f"[{k}]" for k in keys}
        sample_ctx.setdefault("Name", "Alex Johnson")
        sample_ctx.setdefault("Company", "Acme Corp")
        sample_ctx.setdefault("City", "Seattle")
        rendered_subj = render_template_string(subj, sample_ctx)
        rendered_html = render_template_string(html, sample_ctx)
        body_content = (
            rendered_html
            if rendered_html.strip()
            else "<p style='color:#6B7280;'>Enter HTML code on the left to see the live rendered preview here.</p>"
        )
        preview_doc = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'></head>"
            "<body style='background:#FFFFFF;color:#1F1F1F;font-family:Segoe UI,Arial,sans-serif;padding:12px;'>"
            f"<div style='color:#555;font-size:12px;margin-bottom:10px;'><b>Subject Preview:</b> {rendered_subj or '(No subject)'}</div>"
            f"<hr style='border:none;border-top:1px solid #ddd;'/>{body_content}"
            "</body></html>"
        )
        self.preview_web.setHtml(preview_doc)

"""Full-window mail popup viewer with attachment list, OS opener, and built-in PDF/file viewer."""

from __future__ import annotations

import html as html_lib
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mailblast.core.security import sanitize_email_html
from mailblast.db.connection import Database
from mailblast.db.repositories.message_repo import AttachmentItem, MailMessage, MessageRepository
from mailblast.ui.widgets.find_replace_bar import FindReplaceBar
from mailblast.workers.imap_worker import AttachmentFetchWorker

_INAPP_VIEWABLE_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".txt", ".csv", ".html", ".htm"}

AVATAR_PALETTE = [
    ("#A8DAB5", "#137333"),  # soft green
    ("#AECBFA", "#174EA6"),  # soft blue
    ("#FDE293", "#B06000"),  # soft amber
    ("#F6AEA9", "#A50E0E"),  # soft coral
    ("#D7AEFB", "#681DA8"),  # soft purple
    ("#A1E3F9", "#00637A"),  # soft teal
]


def initials_for_peer(peer: str) -> str:
    """Return 1-2 uppercase initials for a sender/recipient display string."""
    clean = re.sub(r"^(To:|Draft ->)\s*", "", peer or "").strip()
    name_part = clean.split("<")[0].strip().strip('"').strip("'")
    if not name_part or "@" in name_part and " " not in name_part:
        local = clean.split("@")[0]
        parts = [p for p in re.split(r"[\s._\-]+", local) if p]
    else:
        parts = [p for p in re.split(r"[\s._\-]+", name_part) if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    if parts:
        return parts[0][:2].upper()
    return "?"


def avatar_colors(peer: str) -> tuple[QColor, QColor]:
    """Return deterministic (background, foreground) QColors for an avatar."""
    idx = sum(ord(c) for c in (peer or "")) % len(AVATAR_PALETTE)
    bg_hex, fg_hex = AVATAR_PALETTE[idx]
    return QColor(bg_hex), QColor(fg_hex)


def format_reader_date(date_utc: str) -> str:
    """Format an ISO UTC timestamp into e.g. 'Wed 10/28/2026 11:48 PM'."""
    if not date_utc:
        return ""
    try:
        dt = datetime.fromisoformat(date_utc.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        hour = dt.strftime("%I").lstrip("0") or "12"
        return dt.strftime(f"%a %m/%d/%Y {hour}:%M %p")
    except Exception:
        return date_utc


def format_sender_html(sender: str) -> str:
    """Format 'Name <email@example.com>' with bold name and escaped address."""
    raw = (sender or "(Unknown)").strip()
    if "<" in raw and raw.endswith(">"):
        name, addr = raw.rsplit("<", 1)
        name = name.strip().strip('"').strip("'")
        addr = addr[:-1].strip()
        if name:
            return f"<b>{html_lib.escape(name)}</b>&lt;{html_lib.escape(addr)}&gt;"
        return f"<b>{html_lib.escape(addr)}</b>"
    return f"<b>{html_lib.escape(raw)}</b>"


def _split_addrs(raw: str) -> list[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def format_recipients_summary(to_str: str, cc_str: str, expanded: bool = False) -> tuple[str, int]:
    """Return (display_text, total_recipient_count) keeping collapsed view to 1 line."""
    to_list = _split_addrs(to_str)
    cc_list = _split_addrs(cc_str)
    total = len(to_list) + len(cc_list)

    if expanded:
        parts: list[str] = [f"To: {', '.join(to_list) if to_list else 'You'}"]
        if cc_list:
            parts.append(f"Cc: {', '.join(cc_list)}")
        return "\n".join(parts), total

    to_first = to_list[0] if to_list else "You"
    to_part = f"To: {to_first}"
    if len(to_list) > 1:
        to_part += f" (+{len(to_list) - 1})"

    if cc_list:
        cc_part = f"Cc: {cc_list[0]}"
        if len(cc_list) > 1:
            cc_part += f" (+{len(cc_list) - 1})"
        return f"{to_part}  •  {cc_part}", total
    return to_part, total


def make_reader_icon(kind: str, color_hex: str) -> QIcon:
    """Draw a crisp HiDPI vector icon for the email reader toolbar."""
    size = 36
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(2.0)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    color = QColor(color_hex)
    pen = QPen(color, 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "reply":
        # Left arrowhead + curved tail
        head = QPainterPath()
        head.moveTo(7.5, 4.5)
        head.lineTo(3.2, 8.5)
        head.lineTo(7.5, 12.5)
        p.drawPath(head)
        tail = QPainterPath()
        tail.moveTo(3.5, 8.5)
        tail.lineTo(10.5, 8.5)
        tail.cubicTo(14.0, 8.5, 15.2, 10.8, 15.2, 14.2)
        p.drawPath(tail)
    elif kind == "reply_all":
        # Double left arrowhead + curved tail
        h1 = QPainterPath()
        h1.moveTo(5.8, 4.5)
        h1.lineTo(2.0, 8.5)
        h1.lineTo(5.8, 12.5)
        p.drawPath(h1)
        h2 = QPainterPath()
        h2.moveTo(9.3, 4.5)
        h2.lineTo(5.5, 8.5)
        h2.lineTo(9.3, 12.5)
        p.drawPath(h2)
        tail = QPainterPath()
        tail.moveTo(5.8, 8.5)
        tail.lineTo(11.5, 8.5)
        tail.cubicTo(14.6, 8.5, 15.8, 10.8, 15.8, 14.2)
        p.drawPath(tail)
    elif kind == "forward":
        # Right arrowhead + curved tail
        head = QPainterPath()
        head.moveTo(10.5, 4.5)
        head.lineTo(14.8, 8.5)
        head.lineTo(10.5, 12.5)
        p.drawPath(head)
        tail = QPainterPath()
        tail.moveTo(14.5, 8.5)
        tail.lineTo(7.5, 8.5)
        tail.cubicTo(4.0, 8.5, 2.8, 10.8, 2.8, 14.2)
        p.drawPath(tail)
    elif kind == "find":
        p.drawEllipse(QPointF(7.8, 7.8), 4.5, 4.5)
        p.drawLine(QPointF(11.2, 11.2), QPointF(15.2, 15.2))
    elif kind == "delete":
        p.drawLine(QPointF(3.5, 5.2), QPointF(14.5, 5.2))
        p.drawLine(QPointF(6.8, 3.2), QPointF(11.2, 3.2))
        body = QPainterPath()
        body.moveTo(5.0, 5.2)
        body.lineTo(5.6, 14.5)
        body.lineTo(12.4, 14.5)
        body.lineTo(13.0, 5.2)
        p.drawPath(body)
        p.drawLine(QPointF(7.6, 7.8), QPointF(7.6, 12.2))
        p.drawLine(QPointF(10.4, 7.8), QPointF(10.4, 12.2))
    elif kind == "more":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for x in (4.5, 9.0, 13.5):
            p.drawEllipse(QPointF(x, 9.0), 1.35, 1.35)
    elif kind == "close":
        p.drawLine(QPointF(4.5, 4.5), QPointF(13.5, 13.5))
        p.drawLine(QPointF(13.5, 4.5), QPointF(4.5, 13.5))

    p.end()
    return QIcon(pm)


def open_file_in_os(file_path: str) -> bool:
    """Open a local attachment file using the operating system's default application."""
    p = Path(file_path)
    if not p.is_file():
        return False
    if sys.platform == "win32":
        try:
            os.startfile(str(p))  # type: ignore[attr-defined]
            return True
        except Exception:
            pass
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.resolve())))


def format_email_html_document(body_text: str, body_html: str) -> str:
    """Wrap sanitized email HTML or plain text into a clean HTML5 document."""
    base_css = (
        "html { background-color: #FFFFFF; color: #1F1F1F; "
        "font-family: 'Segoe UI', Arial, sans-serif; font-size: 14px; line-height: 1.5; } "
        "body { margin: 0; padding: 16px; word-wrap: break-word; } "
        "img { max-width: 100%; height: auto; } "
        "table { max-width: 100%; } "
        "a { color: #0B57D0; }"
    )
    if body_html:
        safe_html = sanitize_email_html(body_html)
        low_html = safe_html.lower()
        if "<html" in low_html:
            if "<head" in low_html:
                return re.sub(
                    r"(<head[^>]*>)",
                    rf"\1<style>{base_css}</style>",
                    safe_html,
                    count=1,
                    flags=re.IGNORECASE,
                )
            if "<body" in low_html:
                return re.sub(
                    r"(<body[^>]*>)",
                    rf"<head><meta charset='utf-8'><style>{base_css}</style></head>\1",
                    safe_html,
                    count=1,
                    flags=re.IGNORECASE,
                )
            return f"<style>{base_css}</style>{safe_html}"
        if "<body" in low_html:
            return (
                f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
                f"<style>{base_css}</style></head>{safe_html}</html>"
            )
        return (
            f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<style>{base_css}</style></head><body>{safe_html}</body></html>"
        )
    escaped = html_lib.escape(body_text or "").replace("\n", "<br>")
    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<style>{base_css}</style></head><body>{escaped}</body></html>"
    )


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


class AttachmentPreviewDialog(QDialog):
    """Built-in PDF, image, and document viewer inside MailBlast Desk."""

    def __init__(self, local_path: str, filename: str, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.local_path = local_path
        self.setWindowTitle(f"Viewer — {filename}")
        self.resize(920, 680)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        top = QHBoxLayout()
        top.addWidget(QLabel(f"<b>{html_lib.escape(filename)}</b>"))
        top.addStretch()
        open_os_btn = QPushButton("Open with System App")
        open_os_btn.setObjectName("PrimaryButton")
        open_os_btn.clicked.connect(self._open_os)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        top.addWidget(open_os_btn)
        top.addWidget(close_btn)
        layout.addLayout(top)

        self.viewer = QWebEngineView()
        settings = self.viewer.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
        if hasattr(QWebEngineSettings.WebAttribute, "PdfViewerEnabled"):
            settings.setAttribute(QWebEngineSettings.WebAttribute.PdfViewerEnabled, True)
        self.viewer.setUrl(QUrl.fromLocalFile(str(Path(local_path).resolve())))
        layout.addWidget(self.viewer, 1)

    def _open_os(self) -> None:
        if not open_file_in_os(self.local_path):
            QMessageBox.warning(self, "File Not Found", f"Could not open:\n{self.local_path}")

    def closeEvent(self, event) -> None:
        self.viewer.setUrl(QUrl("about:blank"))
        self.viewer.deleteLater()
        super().closeEvent(event)


class MailDetailDialog(QDialog):
    """Full-screen/popup email reader with attachments, OS open, and in-app PDF viewer."""

    reply_requested = Signal(object)
    forward_requested = Signal(object)
    deleted = Signal(int)

    def __init__(self, db: Database, message: MailMessage, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.db = db
        self.msg_repo = MessageRepository(db)
        self.msg = message
        self._fetch_worker: AttachmentFetchWorker | None = None

        self.setWindowTitle(message.subject or "(No Subject)")
        self.resize(960, 680)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(8)

        # Subject title above the card
        subj_lbl = QLabel(message.subject or "(No Subject)")
        subj_lbl.setObjectName("ReaderSubject")
        subj_lbl.setWordWrap(True)
        subj_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(subj_lbl)

        # Rounded message card
        card = QFrame()
        card.setObjectName("ReaderCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        # Header row inside card
        hdr_widget = QWidget()
        hdr_row = QHBoxLayout(hdr_widget)
        hdr_row.setContentsMargins(20, 16, 20, 10)
        hdr_row.setSpacing(12)

        avatar_lbl = QLabel(initials_for_peer(message.sender))
        avatar_lbl.setFixedSize(40, 40)
        avatar_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bg_c, fg_c = avatar_colors(message.sender)
        avatar_lbl.setStyleSheet(
            f"background-color: {bg_c.name()}; color: {fg_c.name()}; "
            "border-radius: 20px; font-weight: 700; font-size: 14px;"
        )
        hdr_row.addWidget(avatar_lbl, 0, Qt.AlignmentFlag.AlignTop)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)
        sender_lbl = QLabel(format_sender_html(message.sender))
        sender_lbl.setObjectName("ReaderSender")
        sender_lbl.setTextFormat(Qt.TextFormat.RichText)
        sender_lbl.setWordWrap(True)
        sender_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        to_text, rec_total = format_recipients_summary(message.recipients_to, message.recipients_cc, expanded=False)
        self._rec_expanded = False
        self._rec_total = rec_total

        rec_row = QHBoxLayout()
        rec_row.setContentsMargins(0, 0, 0, 0)
        rec_row.setSpacing(6)
        self.recipient_lbl = QLabel(to_text)
        self.recipient_lbl.setObjectName("ReaderMeta")
        self.recipient_lbl.setWordWrap(True)
        self.recipient_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rec_row.addWidget(self.recipient_lbl)

        self.rec_toggle_btn = QPushButton(f"Show all ({rec_total})")
        self.rec_toggle_btn.setFlat(True)
        self.rec_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rec_toggle_btn.setStyleSheet(
            "QPushButton { color: #0B57D0; border: none; background: transparent; "
            "padding: 0 4px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { text-decoration: underline; }"
        )
        self.rec_toggle_btn.setVisible(rec_total > 2)
        self.rec_toggle_btn.clicked.connect(self._toggle_recipients)
        rec_row.addWidget(self.rec_toggle_btn)
        rec_row.addStretch()

        meta_col.addWidget(sender_lbl)
        meta_col.addLayout(rec_row)
        hdr_row.addLayout(meta_col, 1)

        right_col = QVBoxLayout()
        right_col.setSpacing(4)
        act_row = QHBoxLayout()
        act_row.setSpacing(2)
        act_row.addStretch()

        is_dark = self.palette().window().color().lightness() < 128
        reply_color = "#B388FF" if is_dark else "#7B42BC"
        fwd_color = "#8AB4F8" if is_dark else "#0B57D0"
        muted_color = "#C4C7C5" if is_dark else "#5F6368"

        def _icon_btn(icon_kind: str, color: str, tip: str) -> QToolButton:
            b = QToolButton()
            b.setObjectName("ReaderIconBtn")
            b.setIcon(make_reader_icon(icon_kind, color))
            b.setIconSize(QSize(18, 18))
            b.setFixedSize(30, 28)
            b.setToolTip(tip)
            return b

        reply_btn = _icon_btn("reply", reply_color, "Reply")
        reply_btn.clicked.connect(lambda: (self.reply_requested.emit(self.msg), self.accept()))

        fwd_btn = _icon_btn("forward", fwd_color, "Forward")
        fwd_btn.clicked.connect(lambda: (self.forward_requested.emit(self.msg), self.accept()))

        divider = QFrame()
        divider.setObjectName("ReaderDivider")
        divider.setFixedHeight(16)

        find_btn = _icon_btn("find", muted_color, "Find in Mail (Ctrl+F)")

        del_btn = _icon_btn("delete", muted_color, "Delete")
        del_btn.clicked.connect(self._delete_this)

        close_btn = _icon_btn("close", muted_color, "Close")
        close_btn.clicked.connect(self.accept)

        act_row.addWidget(reply_btn)
        act_row.addWidget(fwd_btn)
        act_row.addWidget(divider)
        act_row.addWidget(find_btn)
        act_row.addWidget(del_btn)
        act_row.addWidget(close_btn)
        right_col.addLayout(act_row)

        date_lbl = QLabel(format_reader_date(message.date_utc))
        date_lbl.setObjectName("ReaderDate")
        date_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        right_col.addWidget(date_lbl)

        hdr_row.addLayout(right_col, 0)
        hdr_row.setAlignment(right_col, Qt.AlignmentFlag.AlignTop)
        card_layout.addWidget(hdr_widget)

        # Attachments container
        self.att_container = QWidget()
        self.att_layout = QHBoxLayout(self.att_container)
        self.att_layout.setContentsMargins(20, 4, 20, 6)
        self.att_layout.setSpacing(6)
        card_layout.addWidget(self.att_container)

        # Web reader + Find bar
        self.web_view = QWebEngineView()
        self.web_view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.JavascriptEnabled, False
        )
        self.find_bar = FindReplaceBar(self.web_view, allow_replace=False, parent=self)
        find_btn.clicked.connect(lambda: self.find_bar.open_find(show_replace=False))
        find_sc = QShortcut(QKeySequence("Ctrl+F"), self)
        find_sc.activated.connect(lambda: self.find_bar.open_find(show_replace=False))

        body_wrap = QWidget()
        body_layout = QVBoxLayout(body_wrap)
        body_layout.setContentsMargins(10, 0, 10, 10)
        body_layout.setSpacing(4)
        body_layout.addWidget(self.find_bar)
        self.web_view.setHtml(format_email_html_document(message.body_text, message.body_html))
        body_layout.addWidget(self.web_view, 1)
        card_layout.addWidget(body_wrap, 1)

        layout.addWidget(card, 1)

        self._load_attachments()

    def _toggle_recipients(self) -> None:
        self._rec_expanded = not self._rec_expanded
        txt, total = format_recipients_summary(
            self.msg.recipients_to, self.msg.recipients_cc, expanded=self._rec_expanded
        )
        self.recipient_lbl.setText(txt)
        self.rec_toggle_btn.setText("Hide" if self._rec_expanded else f"Show all ({total})")

    def _clear_att_layout(self) -> None:
        while self.att_layout.count():
            item = self.att_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _load_attachments(self) -> None:
        atts = self.msg_repo.list_attachments(self.msg.id)
        if atts:
            self._render_attachments(atts)
            return
        if self.msg.has_attachments and self.msg.uid:
            self._clear_att_layout()
            self.att_layout.addWidget(QLabel("Downloading attachments from server..."))
            self.att_layout.addStretch()
            self.att_container.show()
            self._fetch_worker = AttachmentFetchWorker(self.db, self.msg.id, parent=self)
            self._fetch_worker.fetched.connect(self._on_attachments_fetched)
            self._fetch_worker.failed.connect(self._on_attachments_failed)
            self._fetch_worker.start()
        else:
            self.att_container.hide()

    def _on_attachments_fetched(self, _msg_id: int) -> None:
        atts = self.msg_repo.list_attachments(self.msg.id)
        if atts:
            self._render_attachments(atts)
        else:
            self._clear_att_layout()
            self.att_layout.addWidget(QLabel("No downloadable attachments found."))
            self.att_layout.addStretch()

    def _on_attachments_failed(self, err: str) -> None:
        self._clear_att_layout()
        self.att_layout.addWidget(QLabel(f"Attachment download failed: {err}"))
        self.att_layout.addStretch()

    def _render_attachments(self, atts: list[AttachmentItem]) -> None:
        self._clear_att_layout()
        self.att_layout.addWidget(QLabel("<b>Attachments:</b>"))
        for att in atts:
            open_btn = QPushButton(f"📎 {att.filename} ({_format_size(att.size_bytes)})")
            open_btn.setToolTip("Open attachment using your Windows default app")
            open_btn.clicked.connect(lambda _checked=False, p=att.local_path: self._open_in_os(p))
            self.att_layout.addWidget(open_btn)

            ext = Path(att.filename).suffix.lower()
            if ext in _INAPP_VIEWABLE_EXTS:
                view_btn = QPushButton("View PDF" if ext == ".pdf" else "View")
                view_btn.setToolTip("Preview inside MailBlast Desk")
                view_btn.clicked.connect(
                    lambda _checked=False, p=att.local_path, fn=att.filename: self._open_in_viewer(p, fn)
                )
                self.att_layout.addWidget(view_btn)
        self.att_layout.addStretch()
        self.att_container.show()

    def _open_in_os(self, local_path: str) -> None:
        if not open_file_in_os(local_path):
            QMessageBox.warning(self, "Attachment Missing", f"File not found:\n{local_path}")

    def _open_in_viewer(self, local_path: str, filename: str) -> None:
        if not Path(local_path).is_file():
            QMessageBox.warning(self, "Attachment Missing", f"File not found:\n{local_path}")
            return
        dlg = AttachmentPreviewDialog(local_path, filename, parent=self)
        dlg.exec()

    def _delete_this(self) -> None:
        reply = QMessageBox.question(
            self, "Delete Message", "Delete this message from your mailbox?"
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.msg_repo.delete_messages([self.msg.id])
            self.deleted.emit(self.msg.id)
            self.accept()

    def closeEvent(self, event) -> None:
        if self._fetch_worker and self._fetch_worker.isRunning():
            self._fetch_worker.wait(2000)
        self.web_view.setHtml("")
        self.web_view.deleteLater()
        super().closeEvent(event)

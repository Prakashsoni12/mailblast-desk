"""Full-window mail popup viewer with attachment list, OS opener, and built-in PDF/file viewer."""

from __future__ import annotations

import html as html_lib
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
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
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mailblast.core.security import sanitize_email_html
from mailblast.db.connection import Database
from mailblast.db.repositories.message_repo import AttachmentItem, MailMessage, MessageRepository
from mailblast.ui.widgets.find_replace_bar import FindReplaceBar
from mailblast.ui.widgets.flow_layout import FlowLayout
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


_INLINE_ARTIFACT_RE = re.compile(
    r"^(?:~WRD\d+\.|image\d{3,}\.(?:png|jpe?g|gif|bmp)$|Outlook-[a-z0-9]+\.(?:png|jpe?g|gif)$|oledata\.mso$|winmail\.dat$|themedata\.thmx$|colorschememapping\.xml$)",
    re.IGNORECASE,
)


def is_inline_signature_artifact(filename: str) -> bool:
    """Return True for Outlook/Word inline signature, logo, or theme artifacts."""
    return bool(_INLINE_ARTIFACT_RE.match(Path(filename).name.strip()))


def make_attachment_icon(filename: str) -> QIcon:
    """Return a crisp color-coded file-type badge icon for PDF, Word, Excel, Image, etc."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        bg, label = QColor("#D93025"), "PDF"
    elif ext in (".doc", ".docx", ".rtf", ".odt"):
        bg, label = QColor("#1A73E8"), "W"
    elif ext in (".xls", ".xlsx", ".csv", ".ods"):
        bg, label = QColor("#188038"), "X"
    elif ext in (".ppt", ".pptx", ".odp"):
        bg, label = QColor("#E37400"), "P"
    elif ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"):
        bg, label = QColor("#8430CE"), "IMG"
    elif ext in (".zip", ".rar", ".7z", ".tar", ".gz"):
        bg, label = QColor("#B06000"), "ZIP"
    else:
        bg, label = QColor("#5F6368"), "DOC"

    pm = QPixmap(20, 20)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(1, 2, 18, 16, 4, 4)

    font = QFont("Segoe UI", 6 if len(label) >= 3 else 8, QFont.Weight.Bold)
    p.setFont(font)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(QRect(1, 2, 18, 16), Qt.AlignmentFlag.AlignCenter, label)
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
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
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
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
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
        hdr_row.setContentsMargins(16, 8, 16, 4)
        hdr_row.setSpacing(10)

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

        # Compact Outlook-style Attachments Strip
        self._att_expanded = False
        self._visible_atts: list[AttachmentItem] = []

        self.att_container = QWidget()
        att_outer = QVBoxLayout(self.att_container)
        att_outer.setContentsMargins(16, 0, 16, 4)
        att_outer.setSpacing(2)

        self._att_scroll = QScrollArea()
        self._att_scroll.setWidgetResizable(True)
        self._att_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._att_scroll.setMaximumHeight(36)
        self._att_cards_wrap = QWidget()
        self.att_layout = FlowLayout(self._att_cards_wrap, margin=0, h_spacing=6, v_spacing=4)
        self._att_scroll.setWidget(self._att_cards_wrap)
        att_outer.addWidget(self._att_scroll)

        att_actions = QHBoxLayout()
        att_actions.setContentsMargins(0, 0, 0, 0)
        att_actions.setSpacing(12)

        self._att_toggle_btn = QPushButton("")
        self._att_toggle_btn.setFlat(True)
        self._att_toggle_btn.setFixedHeight(18)
        self._att_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._att_toggle_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; color: #475569; font-size: 11px; padding: 0px 2px; }"
            "QPushButton:hover { color: #0B57D0; text-decoration: underline; }"
        )
        self._att_toggle_btn.clicked.connect(self._toggle_att_expanded)

        self._att_save_all_btn = QPushButton("Save All Attachments")
        self._att_save_all_btn.setFlat(True)
        self._att_save_all_btn.setFixedHeight(18)
        self._att_save_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._att_save_all_btn.setStyleSheet(
            "QPushButton { border: none; background: transparent; color: #475569; font-size: 11px; padding: 0px 2px; }"
            "QPushButton:hover { color: #0B57D0; text-decoration: underline; }"
        )
        self._att_save_all_btn.clicked.connect(self._save_all_attachments)

        att_actions.addWidget(self._att_toggle_btn)
        att_actions.addWidget(self._att_save_all_btn)
        att_actions.addStretch()
        att_outer.addLayout(att_actions)

        self.att_container.hide()
        card_layout.addWidget(self.att_container)

        # Web reader + Find bar
        self.web_view = QWebEngineView()
        self.web_view.setMinimumHeight(180)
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
            w = item.widget() if item is not None else None
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _load_attachments(self) -> None:
        self._att_expanded = False
        atts = self.msg_repo.list_attachments(self.msg.id)
        if atts:
            self._render_attachments(atts)
            return
        if self.msg.has_attachments and self.msg.uid:
            self._visible_atts = []
            self._clear_att_layout()
            self._att_toggle_btn.hide()
            self._att_save_all_btn.hide()
            self.att_layout.addWidget(QLabel("Downloading attachments from server..."))
            self.att_container.show()
            self._fetch_worker = AttachmentFetchWorker(self.db, self.msg.id, parent=self)
            self._fetch_worker.fetched.connect(self._on_attachments_fetched)
            self._fetch_worker.failed.connect(self._on_attachments_failed)
            self._fetch_worker.start()
        else:
            self._visible_atts = []
            self.att_container.hide()

    def _on_attachments_fetched(self, _msg_id: int) -> None:
        atts = self.msg_repo.list_attachments(self.msg.id)
        if atts:
            self._render_attachments(atts)
        else:
            self._visible_atts = []
            self._clear_att_layout()
            self.att_container.hide()

    def _on_attachments_failed(self, err: str) -> None:
        self._clear_att_layout()
        self._att_toggle_btn.hide()
        self._att_save_all_btn.hide()
        self.att_layout.addWidget(QLabel(f"Attachment download failed: {err}"))

    def _toggle_att_expanded(self) -> None:
        self._att_expanded = not self._att_expanded
        self._render_attachments(self._visible_atts)

    def _make_attachment_card(self, att: AttachmentItem) -> QFrame:
        card = QFrame()
        card.setFixedSize(230, 32)
        card.setCursor(Qt.CursorShape.PointingHandCursor)
        card.setStyleSheet(
            "QFrame { background-color: #ffffff; border: 1px solid #dce3ec; border-radius: 6px; }"
            "QFrame:hover { background-color: #f8fafc; border-color: #b6c2d2; }"
        )
        row = QHBoxLayout(card)
        row.setContentsMargins(7, 3, 4, 3)
        row.setSpacing(6)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(make_attachment_icon(att.filename).pixmap(18, 18))
        icon_lbl.setFixedSize(18, 18)
        icon_lbl.setStyleSheet("border: none; background: transparent;")
        row.addWidget(icon_lbl)

        size_txt = _format_size(att.size_bytes)
        name_lbl = QLabel()
        name_lbl.setStyleSheet(
            "border: none; background: transparent; font-size: 11px; color: #1e293b; font-weight: 500;"
        )
        fm = QFontMetrics(name_lbl.font())
        name_lbl.setText(fm.elidedText(att.filename, Qt.TextElideMode.ElideRight, 122))
        name_lbl.setToolTip(f"{att.filename} ({size_txt})")
        row.addWidget(name_lbl, 1)

        size_lbl = QLabel(size_txt)
        size_lbl.setStyleSheet("border: none; background: transparent; font-size: 10px; color: #64748b;")
        row.addWidget(size_lbl)

        ext = Path(att.filename).suffix.lower()
        menu_btn = QToolButton()
        menu_btn.setText("▾")
        menu_btn.setFixedSize(18, 22)
        menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu_btn.setStyleSheet(
            "QToolButton { border: none; background: transparent; color: #475569; font-size: 12px; }"
            "QToolButton:hover { background-color: #e2e8f0; border-radius: 4px; }"
            "QToolButton::menu-indicator { image: none; }"
        )
        menu = QMenu(menu_btn)
        if ext in _INAPP_VIEWABLE_EXTS:
            menu.addAction(
                "Preview",
                lambda _checked=False, p=att.local_path, fn=att.filename: self._open_in_viewer(p, fn),
            )
        menu.addAction(
            "Open",
            lambda _checked=False, p=att.local_path: self._open_in_os(p),
        )
        menu.addAction(
            "Save As...",
            lambda _checked=False, a=att: self._save_single_attachment(a),
        )
        menu_btn.setMenu(menu)
        row.addWidget(menu_btn)

        def _on_card_click(_event) -> None:
            if ext in _INAPP_VIEWABLE_EXTS:
                self._open_in_viewer(att.local_path, att.filename)
            else:
                self._open_in_os(att.local_path)

        card.mousePressEvent = _on_card_click  # type: ignore[method-assign]
        return card

    def _render_attachments(self, atts: list[AttachmentItem]) -> None:
        self._clear_att_layout()
        visible_atts = [a for a in atts if not is_inline_signature_artifact(a.filename)]
        self._visible_atts = visible_atts
        if not visible_atts:
            self.att_container.hide()
            return

        shown = visible_atts if self._att_expanded else visible_atts[:2]
        for att in shown:
            self.att_layout.addWidget(self._make_attachment_card(att))

        self._att_scroll.setMaximumHeight(82 if self._att_expanded and len(visible_atts) > 2 else 36)

        total_bytes = sum(max(0, int(a.size_bytes or 0)) for a in visible_atts)
        if len(visible_atts) > 2:
            if self._att_expanded:
                self._att_toggle_btn.setText("⌃ Show fewer attachments")
            else:
                self._att_toggle_btn.setText(
                    f"⌄ Show all {len(visible_atts)} attachments ({_format_size(total_bytes)})"
                )
            self._att_toggle_btn.show()
        else:
            self._att_toggle_btn.hide()

        self._att_save_all_btn.setVisible(len(visible_atts) > 0)
        self.att_container.show()

    def _save_single_attachment(self, att: AttachmentItem) -> None:
        src = Path(att.local_path)
        if not src.is_file():
            QMessageBox.warning(self, "Attachment Missing", f"File not found:\n{att.local_path}")
            return
        dest, _ = QFileDialog.getSaveFileName(self, "Save Attachment", att.filename)
        if dest:
            shutil.copy2(src, dest)

    def _save_all_attachments(self) -> None:
        if not self._visible_atts:
            return
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Save Attachments")
        if not folder:
            return
        saved = 0
        dest_dir = Path(folder)
        for att in self._visible_atts:
            src = Path(att.local_path)
            if src.is_file():
                shutil.copy2(src, dest_dir / att.filename)
                saved += 1
        QMessageBox.information(
            self, "Saved", f"Saved {saved} attachment(s) to:\n{folder}"
        )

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

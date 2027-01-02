"""Gmail-style Inbox view with folders, FTS5 search, safe HTML reader, and Reply/Forward."""

from __future__ import annotations

import html as html_lib
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from mailblast.core.security import sanitize_email_html
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import AccountRepository
from mailblast.db.repositories.message_repo import AttachmentItem, MailMessage, MessageRepository
from mailblast.ui.views.compose_dialog import ComposeDialog
from mailblast.ui.views.mail_detail_dialog import (
    _INAPP_VIEWABLE_EXTS,
    AttachmentFetchWorker,
    AttachmentPreviewDialog,
    MailDetailDialog,
    _format_size,
    avatar_colors as _avatar_colors,
    format_email_html_document,
    format_reader_date,
    format_recipients_summary,
    format_sender_html,
    initials_for_peer as _initials_for_peer,
    is_inline_signature_artifact,
    make_attachment_icon,
    make_reader_icon,
    open_file_in_os,
)
from mailblast.ui.widgets.find_replace_bar import FindReplaceBar
from mailblast.ui.widgets.flow_layout import FlowLayout

_META_ROLE = Qt.ItemDataRole.UserRole + 1
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _format_short_date(date_utc: str) -> str:
    if not date_utc:
        return ""
    try:
        dt = datetime.fromisoformat(date_utc.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        if dt.date() == now.date():
            return dt.strftime("%H:%M")
        if dt.year == now.year:
            return dt.strftime("%b %d")
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return date_utc[:10]


def _make_snippet(body_text: str, body_html: str) -> str:
    raw = body_text or _TAG_RE.sub(" ", body_html or "")
    return _WS_RE.sub(" ", raw).strip()[:140]


def _build_empty_envelope_pixmap(is_dark: bool) -> QPixmap:
    """Draw a modern open-envelope illustration for the empty reading pane."""
    w, h = 140, 128
    pm = QPixmap(w * 2, h * 2)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(2.0)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # 1. Open back flap (purple-to-blue gradient)
    flap = QPainterPath()
    flap.moveTo(14, 52)
    flap.lineTo(64, 13)
    flap.quadTo(70, 8, 76, 13)
    flap.lineTo(126, 52)
    flap.lineTo(126, 62)
    flap.lineTo(14, 62)
    flap.closeSubpath()

    flap_grad = QLinearGradient(70, 8, 70, 62)
    flap_grad.setColorAt(0.0, QColor("#C084FC"))
    flap_grad.setColorAt(0.55, QColor("#60A5FA"))
    flap_grad.setColorAt(1.0, QColor("#2563EB"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(flap_grad)
    p.drawPath(flap)

    # 2. Inner pocket shadow
    pocket = QPainterPath()
    pocket.moveTo(14, 52)
    pocket.lineTo(70, 92)
    pocket.lineTo(126, 52)
    pocket.lineTo(126, 108)
    pocket.lineTo(14, 108)
    pocket.closeSubpath()
    pocket_grad = QLinearGradient(14, 52, 126, 92)
    pocket_grad.setColorAt(0.0, QColor("#38BDF8"))
    pocket_grad.setColorAt(0.5, QColor("#2563EB"))
    pocket_grad.setColorAt(1.0, QColor("#38BDF8"))
    p.setBrush(pocket_grad)
    p.drawPath(pocket)

    # 3. Letter card rising out of the envelope
    card_grad = QLinearGradient(70, 24, 70, 96)
    if is_dark:
        card_grad.setColorAt(0.0, QColor("#323846"))
        card_grad.setColorAt(1.0, QColor("#222834"))
        card_border = QColor("#4A5366")
    else:
        card_grad.setColorAt(0.0, QColor("#EEF1F5"))
        card_grad.setColorAt(0.65, QColor("#E2ECF7"))
        card_grad.setColorAt(1.0, QColor("#CFE7F5"))
        card_border = QColor("#C9D1DC")
    p.setBrush(card_grad)
    p.setPen(QPen(card_border, 1.0))
    p.drawRoundedRect(QRect(28, 24, 84, 72), 8, 8)

    # 4. Left & right front envelope folds
    if is_dark:
        fold_hi, fold_lo = QColor("#2C313C"), QColor("#20242D")
        fold_border = QColor("#3D4454")
    else:
        fold_hi, fold_lo = QColor("#FFFFFF"), QColor("#E3E7EE")
        fold_border = QColor("#D0D7E2")

    left_fold = QPainterPath()
    left_fold.moveTo(14, 52)
    left_fold.lineTo(74, 94)
    left_fold.lineTo(24, 114)
    left_fold.quadTo(14, 114, 14, 104)
    left_fold.closeSubpath()
    lg = QLinearGradient(14, 52, 60, 114)
    lg.setColorAt(0.0, fold_hi)
    lg.setColorAt(1.0, fold_lo)
    p.setBrush(lg)
    p.setPen(QPen(fold_border, 0.9))
    p.drawPath(left_fold)

    right_fold = QPainterPath()
    right_fold.moveTo(126, 52)
    right_fold.lineTo(66, 94)
    right_fold.lineTo(116, 114)
    right_fold.quadTo(126, 114, 126, 104)
    right_fold.closeSubpath()
    rg = QLinearGradient(126, 52, 80, 114)
    rg.setColorAt(0.0, fold_hi)
    rg.setColorAt(1.0, fold_lo)
    p.setBrush(rg)
    p.drawPath(right_fold)

    # 5. Bottom front fold
    bottom_fold = QPainterPath()
    bottom_fold.moveTo(14, 104)
    bottom_fold.quadTo(14, 114, 24, 114)
    bottom_fold.lineTo(116, 114)
    bottom_fold.quadTo(126, 114, 126, 104)
    bottom_fold.lineTo(76, 76)
    bottom_fold.quadTo(70, 72, 64, 76)
    bottom_fold.closeSubpath()
    bg = QLinearGradient(70, 72, 70, 114)
    bg.setColorAt(0.0, fold_hi)
    bg.setColorAt(1.0, fold_lo)
    p.setBrush(bg)
    p.setPen(QPen(fold_border, 0.9))
    p.drawPath(bottom_fold)

    p.end()
    return pm


class _GmailRowDelegate(QStyledItemDelegate):
    """Paints each mail list row with Avatar (replaced by Checkbox on hover), hover action icons, and attachment pills."""

    @staticmethod
    def checkbox_rect(rect: QRect) -> QRect:
        """Left-side checkbox hitbox (same spot as the circular avatar)."""
        return QRect(rect.left() + 18, rect.top() + 18, 20, 20)

    @staticmethod
    def action_rects(rect: QRect) -> tuple[QRect, QRect, QRect, QRect, QRect]:
        """Return (read_rect, star_rect, flag_rect, pin_rect, delete_rect)."""
        y_top = rect.top() + 8
        w, h = 22, 20
        pin_rect = QRect(rect.right() - 10 - w, y_top, w, h)
        flag_rect = QRect(pin_rect.left() - 2 - w, y_top, w, h)
        star_rect = QRect(flag_rect.left() - 2 - w, y_top, w, h)
        read_rect = QRect(star_rect.left() - 2 - w, y_top, w, h)
        delete_rect = QRect(rect.right() - 10 - w, rect.top() + 48, w, 22)
        return read_rect, star_rect, flag_rect, pin_rect, delete_rect

    @classmethod
    def hit_test_action(cls, rect: QRect, pos: QPoint) -> str | None:
        if cls.checkbox_rect(rect).contains(pos):
            return "toggle_check"
        read_r, star_r, flag_r, pin_r, del_r = cls.action_rects(rect)
        if read_r.contains(pos):
            return "toggle_read"
        if star_r.contains(pos):
            return "is_starred"
        if flag_r.contains(pos):
            return "is_flagged"
        if pin_r.contains(pos):
            return "is_pinned"
        if del_r.contains(pos):
            return "delete_one"
        return None

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        meta = index.data(_META_ROLE)
        if isinstance(meta, dict) and (meta.get("att_names") or meta.get("has_attachments")):
            return QSize(option.rect.width(), 104)
        return QSize(option.rect.width(), 78)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        meta = index.data(_META_ROLE)
        if not isinstance(meta, dict):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = option.rect
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        is_dark = option.palette.color(QPalette.ColorRole.Window).lightness() < 128

        if is_selected:
            bg = QColor("#1F3A5F") if is_dark else QColor("#E8F0FE")
        elif is_hover:
            bg = QColor("#272B35") if is_dark else QColor("#F5F8FD")
        else:
            bg = QColor("#20232A") if is_dark else QColor("#FFFFFF")
        painter.fillRect(rect, bg)

        text_primary = QColor("#E8EAED") if is_dark else QColor("#1F1F1F")
        text_muted = QColor("#9AA0A6") if is_dark else QColor("#5F6368")
        accent = QColor("#8AB4F8") if is_dark else QColor("#0B57D0")
        divider = QColor("#2F3440") if is_dark else QColor("#ECEFF4")

        is_checked = bool(meta.get("checked", False))
        is_read = bool(meta.get("is_read", True))
        is_bounce = bool(meta.get("is_bounce", False))
        has_att = bool(meta.get("has_attachments", False))
        att_names: list[str] = list(meta.get("att_names") or [])
        is_pinned = bool(meta.get("is_pinned", False))
        is_starred = bool(meta.get("is_starred", False))
        is_flagged = bool(meta.get("is_flagged", False))
        folder_tag = str(meta.get("folder_tag", ""))
        peer = str(meta.get("peer", ""))
        date_lbl = str(meta.get("date_label", ""))
        subject = str(meta.get("subject", "(No Subject)"))
        snippet = str(meta.get("snippet", ""))

        # Unread left accent bar
        if not is_read:
            painter.fillRect(QRect(rect.left(), rect.top() + 4, 3, rect.height() - 8), accent)

        # Left column: Checkbox on hover/checked, otherwise Circular Initials Avatar
        show_cb = is_hover or is_checked
        if show_cb:
            cb_r = self.checkbox_rect(rect)
            if is_checked:
                painter.setBrush(accent)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRoundedRect(cb_r, 3, 3)
                painter.setPen(QColor("#FFFFFF"))
                cb_font = QFont(option.font)
                cb_font.setPointSize(10)
                cb_font.setBold(True)
                painter.setFont(cb_font)
                painter.drawText(cb_r, Qt.AlignmentFlag.AlignCenter, "✓")
            else:
                painter.setBrush(QColor("#FFFFFF") if not is_dark else QColor("#20232A"))
                painter.setPen(text_muted)
                painter.drawRoundedRect(cb_r, 3, 3)
        else:
            av_r = QRect(rect.left() + 12, rect.top() + 12, 34, 34)
            av_bg, av_fg = _avatar_colors(peer)
            painter.setBrush(av_bg)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(av_r)
            av_font = QFont(option.font)
            av_font.setPointSize(10)
            av_font.setBold(True)
            painter.setFont(av_font)
            painter.setPen(av_fg)
            painter.drawText(av_r, Qt.AlignmentFlag.AlignCenter, _initials_for_peer(peer))

        content_x = rect.left() + 56

        # --- Row 1: Sender / Peer on left; Hover Actions (or Paperclip/Badges) on right ---
        read_r, star_r, flag_r, pin_r, del_r = self.action_rects(rect)
        show_top_actions = is_hover or is_pinned or is_starred or is_flagged

        right_x = rect.right() - 10
        if show_top_actions:
            icon_font = QFont(option.font)
            icon_font.setPointSize(11)
            painter.setFont(icon_font)
            if is_hover:
                painter.setPen(text_muted)
                painter.drawText(read_r, Qt.AlignmentFlag.AlignCenter, "✉" if is_read else "📩")
            if is_hover or is_starred:
                painter.setPen(QColor("#F4B400") if is_starred else text_muted)
                painter.drawText(star_r, Qt.AlignmentFlag.AlignCenter, "★" if is_starred else "☆")
            if is_hover or is_flagged:
                painter.setPen(QColor("#D93025") if is_flagged else text_muted)
                painter.drawText(flag_r, Qt.AlignmentFlag.AlignCenter, "⚑" if is_flagged else "⚐")
            if is_hover or is_pinned:
                painter.setPen(accent if is_pinned else text_muted)
                painter.drawText(pin_r, Qt.AlignmentFlag.AlignCenter, "📌" if is_pinned else "⌖")
            right_x = (read_r.left() if is_hover else star_r.left()) - 6
        elif has_att:
            att_font = QFont(option.font)
            att_font.setPointSize(10)
            painter.setFont(att_font)
            painter.setPen(text_muted)
            att_w = 20
            painter.drawText(
                QRect(right_x - att_w, rect.top() + 8, att_w, 20),
                Qt.AlignmentFlag.AlignCenter,
                "📎",
            )
            right_x -= att_w + 4

        if is_bounce:
            badge_text = "BOUNCE"
            badge_font = QFont(option.font)
            badge_font.setPointSize(8)
            badge_font.setBold(True)
            badge_fm = QFontMetrics(badge_font)
            bw = badge_fm.horizontalAdvance(badge_text) + 10
            badge_rect = QRect(right_x - bw, rect.top() + 10, bw, 16)
            painter.setBrush(QColor("#FCE8E6") if not is_dark else QColor("#5C211D"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(badge_rect, 4, 4)
            painter.setFont(badge_font)
            painter.setPen(QColor("#C5221F") if not is_dark else QColor("#F28B82"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)
            right_x -= bw + 6

        if folder_tag:
            tag_font = QFont(option.font)
            tag_font.setPointSize(8)
            tag_fm = QFontMetrics(tag_font)
            tw = tag_fm.horizontalAdvance(folder_tag) + 10
            tag_rect = QRect(right_x - tw, rect.top() + 10, tw, 16)
            painter.setBrush(QColor("#E8F0FE") if not is_dark else QColor("#2B3548"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(tag_rect, 4, 4)
            painter.setFont(tag_font)
            painter.setPen(accent)
            painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, folder_tag)
            right_x -= tw + 6

        peer_font = QFont(option.font)
        peer_font.setPointSize(10)
        peer_font.setBold(not is_read)
        painter.setFont(peer_font)
        painter.setPen(text_primary)
        peer_fm = QFontMetrics(peer_font)
        peer_avail = max(40, right_x - content_x)
        elided_peer = peer_fm.elidedText(peer, Qt.TextElideMode.ElideRight, peer_avail)
        painter.drawText(
            QRect(content_x, rect.top() + 8, peer_avail, 20),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_peer,
        )

        # --- Row 2: Subject on left, Date/Time on right ---
        date_font = QFont(option.font)
        date_font.setPointSize(9)
        date_font.setBold(not is_read)
        date_fm = QFontMetrics(date_font)
        date_w = date_fm.horizontalAdvance(date_lbl)
        painter.setFont(date_font)
        painter.setPen(accent if not is_read else text_muted)
        painter.drawText(
            QRect(rect.right() - 10 - date_w, rect.top() + 29, date_w, 18),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            date_lbl,
        )

        subj_font = QFont(option.font)
        subj_font.setPointSize(9)
        subj_font.setBold(not is_read)
        subj_fm = QFontMetrics(subj_font)
        subj_avail = max(60, (rect.right() - 18 - date_w) - content_x)
        painter.setFont(subj_font)
        painter.setPen(text_primary)
        elided_subj = subj_fm.elidedText(subject, Qt.TextElideMode.ElideRight, subj_avail)
        painter.drawText(
            QRect(content_x, rect.top() + 29, subj_avail, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_subj,
        )

        # --- Row 3: Snippet on left, Delete trash icon on right on hover ---
        snip_right = del_r.left() - 6 if is_hover else rect.right() - 12
        snip_avail = max(60, snip_right - content_x)
        if snippet:
            snip_font = QFont(option.font)
            snip_font.setPointSize(9)
            snip_fm = QFontMetrics(snip_font)
            elided_snip = snip_fm.elidedText(snippet, Qt.TextElideMode.ElideRight, snip_avail)
            painter.setFont(snip_font)
            painter.setPen(text_muted)
            painter.drawText(
                QRect(content_x, rect.top() + 49, snip_avail, 18),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided_snip,
            )

        if is_hover:
            del_font = QFont(option.font)
            del_font.setPointSize(11)
            painter.setFont(del_font)
            painter.setPen(text_muted)
            painter.drawText(del_r, Qt.AlignmentFlag.AlignCenter, "🗑")

        # --- Row 4: Attachment pill (if attachments exist) ---
        if att_names or has_att:
            first_name = att_names[0] if att_names else "Attachment"
            extra = f" +{len(att_names) - 1}" if len(att_names) > 1 else ""
            pill_font = QFont(option.font)
            pill_font.setPointSize(8)
            pill_fm = QFontMetrics(pill_font)
            pill_text = f"📄 {pill_fm.elidedText(first_name, Qt.TextElideMode.ElideMiddle, 140)}{extra}"
            pw = min(max(90, pill_fm.horizontalAdvance(pill_text) + 18), rect.width() - content_x - 14)
            pill_r = QRect(content_x, rect.top() + 72, pw, 22)
            painter.setBrush(QColor("#FFFFFF") if not is_dark else QColor("#262A33"))
            painter.setPen(QColor("#D0D7DE") if not is_dark else QColor("#3B404E"))
            painter.drawRoundedRect(pill_r, 5, 5)
            painter.setFont(pill_font)
            painter.setPen(text_primary)
            painter.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, pill_text)

        # Bottom hairline divider
        painter.setPen(divider)
        painter.drawLine(rect.left(), rect.bottom(), rect.right(), rect.bottom())
        painter.restore()


class InboxView(QWidget):
    """Unified multi-account IMAP inbox with search and bounce folder."""

    sync_requested = Signal()
    resync_requested = Signal()

    FOLDERS = [
        ("Inbox", "inbox"),
        ("Starred", "starred"),
        ("Flagged", "flagged"),
        ("Sent", "sent"),
        ("Drafts", "drafts"),
        ("Bounced / Undelivered", "undelivered"),
        ("Spam", "spam"),
    ]

    CATEGORIES = [
        ("All", "all"),
        ("Primary", "primary"),
        ("Promotions", "promotions"),
        ("Social", "social"),
        ("Updates", "updates"),
    ]

    def __init__(self, db: Database, page_limit: int = 500, parent=None) -> None:
        super().__init__(parent)
        self.db = db
        self.account_repo = AccountRepository(db)
        self.msg_repo = MessageRepository(db)
        self._current_role = "inbox"
        self._current_category = "all"
        self._current_msg: MailMessage | None = None
        self._rec_expanded = False
        self._att_expanded = False
        self._visible_atts: list[AttachmentItem] = []
        self._att_fetch_worker: AttachmentFetchWorker | None = None
        self._page_limit = max(50, int(page_limit))

        self._build_ui()
        self.refresh_accounts()
        self.refresh_messages()

    def set_page_limit(self, limit: int) -> None:
        self._page_limit = max(50, int(limit))

    def release_idle_resources(self) -> None:
        """Clear WebEngine reader content when idle or minimized to free renderer RAM."""
        if self._current_msg is None:
            self.web_reader.setHtml("")

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # Top toolbar
        top = QHBoxLayout()
        self.account_combo = QComboBox()
        self.account_combo.currentIndexChanged.connect(self.refresh_messages)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search mail (subject, sender, body)...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self.refresh_messages)

        self.global_search_check = QCheckBox("All Folders")
        self.global_search_check.setToolTip("Search across Inbox, Sent, Drafts, Spam, Starred, and Flagged")
        self.global_search_check.toggled.connect(self.refresh_messages)

        self.sync_btn = QPushButton("Sync Now")
        self.sync_btn.clicked.connect(self.sync_requested.emit)

        compose_btn = QPushButton("Compose")
        compose_btn.setObjectName("PrimaryButton")
        compose_btn.clicked.connect(self._compose_new)

        top.addWidget(QLabel("Account:"))
        top.addWidget(self.account_combo, 1)
        top.addWidget(self.search_edit, 3)
        top.addWidget(self.global_search_check)
        top.addWidget(self.sync_btn)
        top.addWidget(compose_btn)
        root.addLayout(top)

        # Gmail-style Category Tabs row directly below top navbar
        self.category_bar = QWidget()
        cat_layout = QHBoxLayout(self.category_bar)
        cat_layout.setContentsMargins(0, 0, 0, 0)
        cat_layout.setSpacing(4)
        self.cat_group = QButtonGroup(self)
        self.cat_group.setExclusive(True)
        self._cat_buttons: dict[str, QPushButton] = {}
        for cat_label, cat_key in self.CATEGORIES:
            cbtn = QPushButton(cat_label)
            cbtn.setObjectName("CategoryTab")
            cbtn.setCheckable(True)
            if cat_key == "all":
                cbtn.setChecked(True)
            cbtn.setProperty("category_key", cat_key)
            self.cat_group.addButton(cbtn)
            cat_layout.addWidget(cbtn)
            self._cat_buttons[cat_key] = cbtn
        cat_layout.addStretch()
        self.cat_group.buttonClicked.connect(self._on_category_clicked)
        root.addWidget(self.category_bar)

        self.sync_loader = QProgressBar()
        self.sync_loader.setRange(0, 0)
        self.sync_loader.setFixedHeight(5)
        self.sync_loader.setTextVisible(False)
        self.sync_loader.hide()
        root.addWidget(self.sync_loader)

        # 2-pane splitter: (Select-All Bar + Message List) | Reader
        splitter = QSplitter(Qt.Orientation.Horizontal)

        list_pane = QWidget()
        lp_layout = QVBoxLayout(list_pane)
        lp_layout.setContentsMargins(0, 0, 0, 0)
        lp_layout.setSpacing(4)

        select_bar = QHBoxLayout()
        select_bar.setContentsMargins(4, 0, 4, 0)
        self.select_all_check = QCheckBox("Select All")
        self.select_all_check.toggled.connect(self._on_select_all_toggled)
        self.selected_count_lbl = QLabel("")
        self.list_delete_btn = QPushButton("Delete Selected")
        self.list_delete_btn.clicked.connect(self._delete_selected)
        self.list_delete_btn.hide()
        select_bar.addWidget(self.select_all_check)
        select_bar.addWidget(self.selected_count_lbl)
        select_bar.addStretch()
        select_bar.addWidget(self.list_delete_btn)
        lp_layout.addLayout(select_bar)

        self.msg_list = QListWidget()
        self.msg_list.setMouseTracking(True)
        self.msg_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.msg_list.setItemDelegate(_GmailRowDelegate(self.msg_list))
        self.msg_list.viewport().installEventFilter(self)
        self.msg_list.itemSelectionChanged.connect(self._on_message_selected)
        self.msg_list.itemDoubleClicked.connect(self._on_message_double_clicked)
        lp_layout.addWidget(self.msg_list, 1)

        del_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.msg_list)
        del_shortcut.activated.connect(self._delete_selected)

        reader_pane = QWidget()
        rp_outer = QVBoxLayout(reader_pane)
        rp_outer.setContentsMargins(10, 4, 4, 4)
        rp_outer.setSpacing(0)

        self.reader_stack = QStackedWidget()

        # Page 0: Empty state (centered envelope illustration + text)
        empty_page = QWidget()
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.setContentsMargins(24, 24, 24, 24)
        empty_layout.setSpacing(6)
        empty_layout.addStretch(1)

        self.empty_icon_lbl = QLabel()
        self.empty_icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_icon_lbl)

        empty_title = QLabel("Select an item to read")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_title.setStyleSheet("font-size: 15px; font-weight: 600;")
        empty_layout.addWidget(empty_title)

        empty_sub = QLabel("Nothing is selected")
        empty_sub.setObjectName("ReaderMeta")
        empty_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_sub.setStyleSheet("font-size: 13px;")
        empty_layout.addWidget(empty_sub)

        empty_layout.addStretch(1)
        self.reader_stack.addWidget(empty_page)

        # Page 1: Message view (Subject + Rounded Card)
        msg_page = QWidget()
        r_layout = QVBoxLayout(msg_page)
        r_layout.setContentsMargins(0, 0, 0, 0)
        r_layout.setSpacing(8)

        # Subject title above the white/dark card (Outlook-style)
        self.msg_header_lbl = QLabel("Select a message to read")
        self.msg_header_lbl.setObjectName("ReaderSubject")
        self.msg_header_lbl.setWordWrap(True)
        self.msg_header_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        r_layout.addWidget(self.msg_header_lbl)

        # Rounded message card
        self.reader_card = QFrame()
        self.reader_card.setObjectName("ReaderCard")
        card_layout = QVBoxLayout(self.reader_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        # Card header: Avatar | Sender + To | Right-aligned Action Icons + Date
        self.card_header = QWidget()
        hdr_row = QHBoxLayout(self.card_header)
        hdr_row.setContentsMargins(16, 8, 16, 4)
        hdr_row.setSpacing(10)

        self.avatar_lbl = QLabel("?")
        self.avatar_lbl.setFixedSize(40, 40)
        self.avatar_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hdr_row.addWidget(self.avatar_lbl, 0, Qt.AlignmentFlag.AlignTop)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)
        self.sender_lbl = QLabel()
        self.sender_lbl.setObjectName("ReaderSender")
        self.sender_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.sender_lbl.setWordWrap(True)
        self.sender_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        rec_row = QHBoxLayout()
        rec_row.setContentsMargins(0, 0, 0, 0)
        rec_row.setSpacing(6)
        self.recipient_lbl = QLabel()
        self.recipient_lbl.setObjectName("ReaderMeta")
        self.recipient_lbl.setWordWrap(True)
        self.recipient_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rec_row.addWidget(self.recipient_lbl)

        self.rec_toggle_btn = QPushButton("Show all")
        self.rec_toggle_btn.setFlat(True)
        self.rec_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rec_toggle_btn.setStyleSheet(
            "QPushButton { color: #0B57D0; border: none; background: transparent; "
            "padding: 0 4px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { text-decoration: underline; }"
        )
        self.rec_toggle_btn.clicked.connect(self._toggle_recipients)
        self.rec_toggle_btn.hide()
        rec_row.addWidget(self.rec_toggle_btn)
        rec_row.addStretch()

        meta_col.addWidget(self.sender_lbl)
        meta_col.addLayout(rec_row)
        hdr_row.addLayout(meta_col, 1)

        right_col = QVBoxLayout()
        right_col.setSpacing(4)
        action_row = QHBoxLayout()
        action_row.setSpacing(2)
        action_row.addStretch()

        self.edit_draft_btn = QPushButton("Edit Draft")
        self.edit_draft_btn.setObjectName("PrimaryButton")
        self.edit_draft_btn.clicked.connect(self._edit_current_draft)
        self.edit_draft_btn.hide()

        self.reply_btn = QToolButton()
        self.reply_btn.setObjectName("ReaderIconBtn")
        self.reply_btn.setIconSize(QSize(18, 18))
        self.reply_btn.setFixedSize(30, 28)
        self.reply_btn.setToolTip("Reply")
        self.reply_btn.clicked.connect(self._reply_current)

        self.reply_all_btn = QToolButton()
        self.reply_all_btn.setObjectName("ReaderIconBtn")
        self.reply_all_btn.setIconSize(QSize(18, 18))
        self.reply_all_btn.setFixedSize(30, 28)
        self.reply_all_btn.setToolTip("Reply All")
        self.reply_all_btn.clicked.connect(self._reply_all_current)

        self.forward_btn = QToolButton()
        self.forward_btn.setObjectName("ReaderIconBtn")
        self.forward_btn.setIconSize(QSize(18, 18))
        self.forward_btn.setFixedSize(30, 28)
        self.forward_btn.setToolTip("Forward")
        self.forward_btn.clicked.connect(self._forward_current)

        hdr_divider = QFrame()
        hdr_divider.setObjectName("ReaderDivider")
        hdr_divider.setFixedHeight(16)

        self.find_in_mail_btn = QToolButton()
        self.find_in_mail_btn.setObjectName("ReaderIconBtn")
        self.find_in_mail_btn.setIconSize(QSize(18, 18))
        self.find_in_mail_btn.setFixedSize(30, 28)
        self.find_in_mail_btn.setToolTip("Find in Mail (Ctrl+F)")

        self.delete_btn = QToolButton()
        self.delete_btn.setObjectName("ReaderIconBtn")
        self.delete_btn.setIconSize(QSize(18, 18))
        self.delete_btn.setFixedSize(30, 28)
        self.delete_btn.setToolTip("Delete")
        self.delete_btn.clicked.connect(self._delete_selected)

        self.more_btn = QToolButton()
        self.more_btn.setObjectName("ReaderIconBtn")
        self.more_btn.setIconSize(QSize(18, 18))
        self.more_btn.setFixedSize(30, 28)
        self.more_btn.setToolTip("More actions")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more_menu = QMenu(self.more_btn)
        more_menu.addAction("Open in Full Window", self._open_current_full_window)
        more_menu.addAction("Mark as Unread", self._mark_current_unread)
        more_menu.addSeparator()
        more_menu.addAction("Toggle Star", lambda: self._toggle_current_marker("is_starred"))
        more_menu.addAction("Toggle Flag", lambda: self._toggle_current_marker("is_flagged"))
        more_menu.addAction("Toggle Pin", lambda: self._toggle_current_marker("is_pinned"))
        self.more_btn.setMenu(more_menu)

        self._refresh_reader_icons()

        action_row.addWidget(self.edit_draft_btn)
        action_row.addWidget(self.reply_btn)
        action_row.addWidget(self.reply_all_btn)
        action_row.addWidget(self.forward_btn)
        action_row.addWidget(hdr_divider)
        action_row.addWidget(self.find_in_mail_btn)
        action_row.addWidget(self.delete_btn)
        action_row.addWidget(self.more_btn)
        right_col.addLayout(action_row)

        self.date_lbl = QLabel()
        self.date_lbl.setObjectName("ReaderDate")
        self.date_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        right_col.addWidget(self.date_lbl)

        hdr_row.addLayout(right_col, 0)
        hdr_row.setAlignment(right_col, Qt.AlignmentFlag.AlignTop)
        self.card_header.hide()
        card_layout.addWidget(self.card_header)

        # Compact Outlook-style Attachments Strip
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

        self.web_reader = QWebEngineView()
        self.web_reader.setMinimumHeight(180)
        self.web_reader.settings().setAttribute(
            QWebEngineSettings.WebAttribute.JavascriptEnabled, False
        )
        self.find_bar = FindReplaceBar(self.web_reader, allow_replace=False, parent=self)
        self.find_in_mail_btn.clicked.connect(lambda: self.find_bar.open_find(show_replace=False))
        find_sc = QShortcut(QKeySequence("Ctrl+F"), self)
        find_sc.activated.connect(lambda: self.find_bar.open_find(show_replace=False))

        body_wrap = QWidget()
        body_layout = QVBoxLayout(body_wrap)
        body_layout.setContentsMargins(10, 0, 10, 10)
        body_layout.setSpacing(4)
        body_layout.addWidget(self.find_bar)
        body_layout.addWidget(self.web_reader, 1)
        card_layout.addWidget(body_wrap, 1)

        r_layout.addWidget(self.reader_card, 1)
        self.reader_stack.addWidget(msg_page)
        self.reader_stack.setCurrentIndex(0)
        rp_outer.addWidget(self.reader_stack, 1)

        splitter.addWidget(list_pane)
        splitter.addWidget(reader_pane)
        splitter.setSizes([380, 560])
        root.addWidget(splitter, 1)

        self.sync_status_lbl = QLabel("")
        root.addWidget(self.sync_status_lbl)

    def selected_account_id(self) -> int | None:
        val = self.account_combo.currentData()
        return int(val) if val is not None else None

    def set_sync_status(self, text: str) -> None:
        self.sync_status_lbl.setText(text)

    def set_syncing(self, syncing: bool) -> None:
        self.sync_btn.setEnabled(not syncing)
        self.sync_btn.setText("Syncing..." if syncing else "Sync Now")
        self.sync_loader.setVisible(syncing)

    def refresh_accounts(self) -> None:
        current_data = self.account_combo.currentData()
        self.account_combo.blockSignals(True)
        self.account_combo.clear()
        self.account_combo.addItem("All Accounts", None)
        for acc in self.account_repo.list_all():
            self.account_combo.addItem(f"{acc.label} <{acc.email}>", acc.id)
        if current_data is not None:
            idx = self.account_combo.findData(current_data)
            if idx >= 0:
                self.account_combo.setCurrentIndex(idx)
        self.account_combo.blockSignals(False)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.msg_list.viewport() and event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position().toPoint()
                idx = self.msg_list.indexAt(pos)
                if idx.isValid():
                    rect = self.msg_list.visualRect(idx)
                    action = _GmailRowDelegate.hit_test_action(rect, pos)
                    if action == "toggle_check":
                        item = self.msg_list.item(idx.row())
                        if item is not None:
                            meta = dict(item.data(_META_ROLE) or {})
                            meta["checked"] = not bool(meta.get("checked", False))
                            item.setData(_META_ROLE, meta)
                            self._sync_select_all_state()
                            self.msg_list.viewport().update()
                        return True
                    if action == "toggle_read":
                        msg_id = int(idx.data(Qt.ItemDataRole.UserRole))
                        self.msg_repo.toggle_read(msg_id)
                        self.refresh_messages()
                        return True
                    if action == "delete_one":
                        msg_id = int(idx.data(Qt.ItemDataRole.UserRole))
                        reply = QMessageBox.question(
                            self, "Delete Message", "Delete this message from your mailbox?"
                        )
                        if reply == QMessageBox.StandardButton.Yes:
                            self.msg_repo.delete_messages([msg_id])
                            if self._current_msg and self._current_msg.id == msg_id:
                                self._clear_reader()
                            self.refresh_messages()
                        return True
                    if action:
                        msg_id = int(idx.data(Qt.ItemDataRole.UserRole))
                        self.msg_repo.toggle_message_marker(msg_id, action)
                        self.refresh_messages()
                        return True
        return super().eventFilter(obj, event)

    def _on_select_all_toggled(self, checked: bool) -> None:
        for i in range(self.msg_list.count()):
            item = self.msg_list.item(i)
            if item is not None:
                meta = dict(item.data(_META_ROLE) or {})
                meta["checked"] = checked
                item.setData(_META_ROLE, meta)
        self._update_checked_ui_counts()
        self.msg_list.viewport().update()

    def _sync_select_all_state(self) -> None:
        total = self.msg_list.count()
        checked_cnt = self._checked_count()
        self.select_all_check.blockSignals(True)
        self.select_all_check.setChecked(total > 0 and checked_cnt == total)
        self.select_all_check.blockSignals(False)
        self._update_checked_ui_counts()

    def _checked_count(self) -> int:
        cnt = 0
        for i in range(self.msg_list.count()):
            item = self.msg_list.item(i)
            if item is not None:
                meta = item.data(_META_ROLE)
                if isinstance(meta, dict) and meta.get("checked"):
                    cnt += 1
        return cnt

    def _update_checked_ui_counts(self) -> None:
        cnt = self._checked_count()
        self.selected_count_lbl.setText(f"{cnt} selected" if cnt > 0 else "")
        self.list_delete_btn.setVisible(cnt > 0)

    def _on_category_clicked(self, btn: QPushButton) -> None:
        self._current_category = str(btn.property("category_key") or "all")
        self.refresh_messages()

    def _refresh_category_badges(self) -> None:
        show_cats = self._current_role == "inbox" and not self.global_search_check.isChecked()
        self.category_bar.setVisible(show_cats)
        if not show_cats:
            return
        acc_id = self.account_combo.currentData()
        counts = self.msg_repo.get_unread_category_counts(
            account_id=int(acc_id) if acc_id is not None else None
        )
        for cat_label, cat_key in self.CATEGORIES:
            btn = self._cat_buttons.get(cat_key)
            if not btn:
                continue
            if cat_key == "all":
                total_unread = sum(counts.values())
                btn.setText(f"{cat_label} ({total_unread})" if total_unread > 0 else cat_label)
            else:
                cnt = counts.get(cat_key, 0)
                btn.setText(f"{cat_label} ({cnt})" if cnt > 0 else cat_label)

    def search_all_folders(self, query: str) -> None:
        """Run a global search across all folders from the sidebar or search bar."""
        self.search_edit.setText(query)
        self.global_search_check.setChecked(True)
        self.refresh_messages()

    def set_folder_role(self, role: str) -> None:
        """Switch the active mailbox folder (e.g. inbox, starred, flagged, sent, drafts, undelivered, spam)."""
        self._current_role = role
        if self.global_search_check.isChecked():
            self.global_search_check.blockSignals(True)
            self.global_search_check.setChecked(False)
            self.global_search_check.blockSignals(False)
        self.edit_draft_btn.setVisible(role == "drafts")
        self._clear_reader()
        self.refresh_messages()

    def refresh_messages(self) -> None:
        acc_id = self.account_combo.currentData()
        query = self.search_edit.text().strip()
        effective_role = "all" if self.global_search_check.isChecked() else self._current_role
        effective_cat = (
            self._current_category
            if effective_role == "inbox" and self._current_category != "all"
            else None
        )
        self._refresh_category_badges()
        prev_selected_id = self._current_msg.id if self._current_msg else None
        messages = self.msg_repo.list_message_summaries(
            account_id=int(acc_id) if acc_id is not None else None,
            role=effective_role,
            search_query=query,
            category=effective_cat,
            limit=self._page_limit,
        )
        att_map = self.msg_repo.list_attachment_names_for_messages([m.id for m in messages])
        self.msg_list.setUpdatesEnabled(False)
        self.msg_list.blockSignals(True)
        try:
            self.msg_list.clear()
            restore_row = -1
            for row_idx, m in enumerate(messages):
                if m.folder_role == "sent" or self._current_role == "sent":
                    peer = f"To: {m.recipients_to}"
                elif m.folder_role == "drafts" or self._current_role == "drafts":
                    peer = f"Draft -> {m.recipients_to or '(No Recipient)'}"
                else:
                    peer = m.sender or "(Unknown)"
                folder_tag = (
                    m.folder_role.upper()
                    if effective_role in ("all", "starred", "flagged") and m.folder_role
                    else ""
                )
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, m.id)
                item.setData(
                    _META_ROLE,
                    {
                        "checked": False,
                        "peer": peer,
                        "subject": m.subject or "(No Subject)",
                        "snippet": _make_snippet(m.body_text, m.body_html),
                        "date_label": _format_short_date(m.date_utc),
                        "is_read": m.is_read,
                        "is_bounce": m.is_bounce,
                        "has_attachments": m.has_attachments,
                        "att_names": att_map.get(m.id, []),
                        "is_pinned": m.is_pinned,
                        "is_starred": m.is_starred,
                        "is_flagged": m.is_flagged,
                        "folder_tag": folder_tag,
                    },
                )
                self.msg_list.addItem(item)
                if prev_selected_id is not None and m.id == prev_selected_id:
                    restore_row = row_idx
            if restore_row >= 0:
                self.msg_list.setCurrentRow(restore_row)
        finally:
            self.msg_list.blockSignals(False)
            self.msg_list.setUpdatesEnabled(True)
        self._sync_select_all_state()

    def _refresh_reader_icons(self) -> None:
        is_dark = self.palette().window().color().lightness() < 128
        reply_color = "#B388FF" if is_dark else "#7B42BC"
        fwd_color = "#8AB4F8" if is_dark else "#0B57D0"
        muted_color = "#C4C7C5" if is_dark else "#5F6368"
        self.reply_btn.setIcon(make_reader_icon("reply", reply_color))
        self.reply_all_btn.setIcon(make_reader_icon("reply_all", reply_color))
        self.forward_btn.setIcon(make_reader_icon("forward", fwd_color))
        self.find_in_mail_btn.setIcon(make_reader_icon("find", muted_color))
        self.delete_btn.setIcon(make_reader_icon("delete", muted_color))
        self.more_btn.setIcon(make_reader_icon("more", muted_color))
        if hasattr(self, "empty_icon_lbl"):
            self.empty_icon_lbl.setPixmap(_build_empty_envelope_pixmap(is_dark))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "reply_btn"):
            self._refresh_reader_icons()
        super().changeEvent(event)

    def _toggle_recipients(self) -> None:
        if not self._current_msg:
            return
        self._rec_expanded = not self._rec_expanded
        txt, total = format_recipients_summary(
            self._current_msg.recipients_to, self._current_msg.recipients_cc, expanded=self._rec_expanded
        )
        self.recipient_lbl.setText(txt)
        self.rec_toggle_btn.setText("Hide" if self._rec_expanded else f"Show all ({total})")

    def _clear_reader(self) -> None:
        self._current_msg = None
        self._rec_expanded = False
        self.msg_header_lbl.setText("Select a message to read")
        self.rec_toggle_btn.hide()
        self.card_header.hide()
        self._visible_atts = []
        self._att_expanded = False
        self._clear_att_layout()
        self.att_container.hide()
        self.web_reader.setHtml("")
        self.reader_stack.setCurrentIndex(0)

    def _on_message_selected(self) -> None:
        items = self.msg_list.selectedItems()
        if not items:
            return
        msg_id = int(items[0].data(Qt.ItemDataRole.UserRole))
        msg = self.msg_repo.get_message(msg_id)
        if not msg:
            return
        self._current_msg = msg
        if not msg.is_read:
            self.msg_repo.mark_read(msg.id)
            meta = items[0].data(_META_ROLE)
            if isinstance(meta, dict):
                meta = dict(meta)
                meta["is_read"] = True
                items[0].setData(_META_ROLE, meta)

        self.msg_header_lbl.setText(msg.subject or "(No Subject)")

        bg_c, fg_c = _avatar_colors(msg.sender)
        self.avatar_lbl.setText(_initials_for_peer(msg.sender))
        self.avatar_lbl.setStyleSheet(
            f"background-color: {bg_c.name()}; color: {fg_c.name()}; "
            "border-radius: 20px; font-weight: 700; font-size: 14px;"
        )
        self.sender_lbl.setText(format_sender_html(msg.sender))

        self._rec_expanded = False
        to_text, rec_total = format_recipients_summary(
            msg.recipients_to, msg.recipients_cc, expanded=False
        )
        self.recipient_lbl.setText(to_text)
        self.rec_toggle_btn.setText(f"Show all ({rec_total})")
        self.rec_toggle_btn.setVisible(rec_total > 2)
        self.date_lbl.setText(format_reader_date(msg.date_utc))
        self.card_header.show()
        self.reader_stack.setCurrentIndex(1)

        self._load_reader_attachments(msg)
        self.web_reader.setHtml(format_email_html_document(msg.body_text, msg.body_html))

    def _clear_att_layout(self) -> None:
        while self.att_layout.count():
            item = self.att_layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _load_reader_attachments(self, msg: MailMessage) -> None:
        self._att_expanded = False
        atts = self.msg_repo.list_attachments(msg.id)
        if atts:
            self._render_reader_attachments(atts)
            return
        if msg.has_attachments and msg.uid:
            self._visible_atts = []
            self._clear_att_layout()
            self._att_toggle_btn.hide()
            self._att_save_all_btn.hide()
            self.att_layout.addWidget(QLabel("Downloading attachments from server..."))
            self.att_container.show()
            if self._att_fetch_worker and self._att_fetch_worker.isRunning():
                self._att_fetch_worker.quit()
                self._att_fetch_worker.wait(500)
            self._att_fetch_worker = AttachmentFetchWorker(self.db, msg.id, parent=self)
            self._att_fetch_worker.fetched.connect(self._on_reader_attachments_fetched)
            self._att_fetch_worker.failed.connect(self._on_reader_attachments_failed)
            self._att_fetch_worker.start()
        else:
            self._visible_atts = []
            self._clear_att_layout()
            self.att_container.hide()

    def _on_reader_attachments_fetched(self, msg_id: int) -> None:
        if self._current_msg is None or self._current_msg.id != msg_id:
            return
        atts = self.msg_repo.list_attachments(msg_id)
        if atts:
            self._render_reader_attachments(atts)
        else:
            self._visible_atts = []
            self._clear_att_layout()
            self.att_container.hide()

    def _on_reader_attachments_failed(self, err: str) -> None:
        self._clear_att_layout()
        self._att_toggle_btn.hide()
        self._att_save_all_btn.hide()
        self.att_layout.addWidget(QLabel(f"Attachment download failed: {err}"))

    def _toggle_att_expanded(self) -> None:
        self._att_expanded = not self._att_expanded
        self._render_reader_attachments(self._visible_atts)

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
        name_lbl.setStyleSheet("border: none; background: transparent; font-size: 11px; color: #1e293b; font-weight: 500;")
        fm = QFontMetrics(name_lbl.font())
        elided_name = fm.elidedText(att.filename, Qt.TextElideMode.ElideRight, 122)
        name_lbl.setText(elided_name)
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
                lambda _checked=False, p=att.local_path, fn=att.filename: self._open_att_in_viewer(p, fn),
            )
        menu.addAction(
            "Open",
            lambda _checked=False, p=att.local_path: self._open_att_in_os(p),
        )
        menu.addAction(
            "Save As...",
            lambda _checked=False, a=att: self._save_single_attachment(a),
        )
        menu_btn.setMenu(menu)
        row.addWidget(menu_btn)

        # Clicking the card itself previews (if supported) or opens in OS
        def _on_card_click(_event) -> None:
            if ext in _INAPP_VIEWABLE_EXTS:
                self._open_att_in_viewer(att.local_path, att.filename)
            else:
                self._open_att_in_os(att.local_path)

        card.mousePressEvent = _on_card_click  # type: ignore[method-assign]
        return card

    def _render_reader_attachments(self, atts: list[AttachmentItem]) -> None:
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

    def _open_att_in_os(self, local_path: str) -> None:
        if not open_file_in_os(local_path):
            QMessageBox.warning(self, "Attachment Missing", f"File not found:\n{local_path}")

    def _open_att_in_viewer(self, local_path: str, filename: str) -> None:
        if not Path(local_path).is_file():
            QMessageBox.warning(self, "Attachment Missing", f"File not found:\n{local_path}")
            return
        dlg = AttachmentPreviewDialog(local_path, filename, parent=self)
        dlg.exec()

    def _delete_selected(self) -> None:
        checked_ids: list[int] = []
        for i in range(self.msg_list.count()):
            item = self.msg_list.item(i)
            if item is not None:
                meta = item.data(_META_ROLE)
                if isinstance(meta, dict) and meta.get("checked"):
                    checked_ids.append(int(item.data(Qt.ItemDataRole.UserRole)))

        if checked_ids:
            ids = checked_ids
        else:
            items = self.msg_list.selectedItems()
            if not items:
                return
            ids = [int(it.data(Qt.ItemDataRole.UserRole)) for it in items]

        count = len(ids)
        reply = QMessageBox.question(
            self,
            "Delete Message" if count == 1 else "Delete Messages",
            f"Delete {count} selected message{'s' if count != 1 else ''} from this mailbox?",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.msg_repo.delete_messages(ids)
        if self._current_msg and self._current_msg.id in ids:
            self._clear_reader()
        self.refresh_messages()

    def _compose_new(self) -> None:
        acc_id = self.account_combo.currentData()
        dlg = ComposeDialog(
            self.account_repo,
            default_account_id=int(acc_id) if acc_id is not None else None,
            msg_repo=self.msg_repo,
            parent=self,
        )
        dlg.exec()
        self.refresh_messages()

    def _on_message_double_clicked(self, item: QListWidgetItem) -> None:
        msg_id = int(item.data(Qt.ItemDataRole.UserRole))
        msg = self.msg_repo.get_message(msg_id)
        if not msg:
            return
        self._current_msg = msg
        if self._current_role == "drafts" or msg.folder_role == "drafts":
            self._edit_current_draft()
            return

        dlg = MailDetailDialog(self.db, msg, parent=self)
        dlg.reply_requested.connect(lambda m: (setattr(self, "_current_msg", m), self._reply_current()))
        dlg.forward_requested.connect(lambda m: (setattr(self, "_current_msg", m), self._forward_current()))
        dlg.deleted.connect(lambda _mid: (self._clear_reader(), self.refresh_messages()))
        dlg.exec()

    def _open_current_full_window(self) -> None:
        if not self._current_msg:
            return
        dlg = MailDetailDialog(self.db, self._current_msg, parent=self)
        dlg.reply_requested.connect(lambda m: (setattr(self, "_current_msg", m), self._reply_current()))
        dlg.forward_requested.connect(lambda m: (setattr(self, "_current_msg", m), self._forward_current()))
        dlg.deleted.connect(lambda _mid: (self._clear_reader(), self.refresh_messages()))
        dlg.exec()

    def _mark_current_unread(self) -> None:
        if not self._current_msg:
            return
        if self._current_msg.is_read:
            self.msg_repo.toggle_read(self._current_msg.id)
            self.refresh_messages()

    def _toggle_current_marker(self, field: str) -> None:
        if not self._current_msg:
            return
        self.msg_repo.toggle_message_marker(self._current_msg.id, field)
        self.refresh_messages()

    def _edit_current_draft(self) -> None:
        if not self._current_msg:
            return
        m = self._current_msg
        dlg = ComposeDialog(
            self.account_repo,
            to_addr=m.recipients_to,
            subject="" if m.subject == "(No Subject)" else m.subject,
            in_reply_to=m.in_reply_to,
            default_account_id=m.account_id,
            msg_repo=self.msg_repo,
            draft_id=m.id if m.uid is None else None,
            body_text=m.body_text,
            parent=self,
        )
        dlg.exec()
        self.refresh_messages()

    def _reply_current(self) -> None:
        if not self._current_msg:
            return
        m = self._current_msg
        subj = m.subject if m.subject.lower().startswith("re:") else f"Re: {m.subject}"
        quoted = f"--- On {m.date_utc}, {m.sender} wrote: ---\n{m.body_text}"
        dlg = ComposeDialog(
            self.account_repo,
            to_addr=m.sender,
            subject=subj,
            quoted_body=quoted,
            in_reply_to=m.message_id,
            default_account_id=m.account_id,
            msg_repo=self.msg_repo,
            parent=self,
        )
        dlg.exec()
        self.refresh_messages()

    def _reply_all_current(self) -> None:
        if not self._current_msg:
            return
        m = self._current_msg
        acc = self.account_repo.get_by_id(m.account_id)
        own_email = acc.email.lower() if acc and acc.email else ""
        seen: set[str] = set()
        recipients: list[str] = []
        for raw in (m.sender, m.recipients_to, m.recipients_cc):
            for part in (raw or "").split(","):
                addr = part.strip()
                if not addr:
                    continue
                low = addr.lower()
                if own_email and own_email in low:
                    continue
                if low not in seen:
                    seen.add(low)
                    recipients.append(addr)
        to_str = ", ".join(recipients) if recipients else m.sender
        subj = m.subject if m.subject.lower().startswith("re:") else f"Re: {m.subject}"
        quoted = f"--- On {m.date_utc}, {m.sender} wrote: ---\n{m.body_text}"
        dlg = ComposeDialog(
            self.account_repo,
            to_addr=to_str,
            subject=subj,
            quoted_body=quoted,
            in_reply_to=m.message_id,
            default_account_id=m.account_id,
            msg_repo=self.msg_repo,
            parent=self,
        )
        dlg.exec()
        self.refresh_messages()

    def _forward_current(self) -> None:
        if not self._current_msg:
            return
        m = self._current_msg
        subj = m.subject if m.subject.lower().startswith("fwd:") else f"Fwd: {m.subject}"
        quoted = f"--- Forwarded message ---\nFrom: {m.sender}\nDate: {m.date_utc}\nSubject: {m.subject}\n\n{m.body_text}"
        dlg = ComposeDialog(
            self.account_repo,
            to_addr="",
            subject=subj,
            quoted_body=quoted,
            default_account_id=m.account_id,
            msg_repo=self.msg_repo,
            parent=self,
        )
        dlg.exec()
        self.refresh_messages()

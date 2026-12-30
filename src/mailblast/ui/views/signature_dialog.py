"""Rich Email Signature Builder with company logo, character/paragraph formatting, alignment, and H/V gap controls."""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFontComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from bs4 import BeautifulSoup


def _image_to_data_uri(path: str) -> str:
    p = Path(path)
    mime, _ = mimetypes.guess_type(str(p))
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def build_signature_html(
    body_fragment_html: str,
    logo_data_uri: str = "",
    logo_width: int = 160,
    logo_layout: str = "below",
    h_word_gap_px: int = 0,
    v_line_gap_px: int = 4,
) -> str:
    """Compose a self-contained HTML signature combining the company logo, rich text, and H/V spacing."""
    # Extract inner body from QTextEdit.toHtml()
    soup = BeautifulSoup(body_fragment_html or "", "html.parser")
    body = soup.find("body")
    inner_html = "".join(str(c) for c in body.contents) if body else (body_fragment_html or "")

    wrap_style = (
        f"word-spacing:{h_word_gap_px}px; "
        f"line-height:{max(1.1, 1.35 + v_line_gap_px * 0.06):.2f};"
    )
    text_block = f"<div data-sig-text='1' style=\"{wrap_style}\">{inner_html}</div>"

    if not logo_data_uri:
        return (
            f"<div data-mailblast-sig='1' data-logo-layout='{logo_layout}' "
            f"data-logo-width='{logo_width}' data-h-gap='{h_word_gap_px}' data-v-gap='{v_line_gap_px}' "
            f"style='margin-top:12px;padding-top:10px;border-top:1px solid #DCE3EC;'>"
            f"{text_block}</div>"
        )

    img_tag = (
        f"<img src='{logo_data_uri}' alt='Company Logo' width='{logo_width}' "
        f"style='display:block;max-width:{logo_width}px;height:auto;' />"
    )
    if logo_layout == "left":
        content = (
            "<table role='presentation' cellspacing='0' cellpadding='0' border='0'>"
            "<tr>"
            f"<td valign='top' style='padding-right:14px;'>{img_tag}</td>"
            f"<td valign='top'>{text_block}</td>"
            "</tr></table>"
        )
    elif logo_layout == "above":
        content = f"<div style='margin-bottom:8px;'>{img_tag}</div>{text_block}"
    else:
        content = f"{text_block}<div style='margin-top:8px;'>{img_tag}</div>"

    return (
        f"<div data-mailblast-sig='1' data-logo-layout='{logo_layout}' "
        f"data-logo-width='{logo_width}' data-h-gap='{h_word_gap_px}' data-v-gap='{v_line_gap_px}' "
        f"style='margin-top:12px;padding-top:10px;border-top:1px solid #DCE3EC;'>"
        f"{content}</div>"
    )


class SignatureDialog(QDialog):
    """Visual signature designer with company logo, font/character styling, alignment, and H/V gap controls."""

    def __init__(self, existing_html: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Email Signature Designer")
        self.resize(920, 620)
        self._logo_data_uri = ""
        self._text_color = QColor("#1F2937")
        self._result_html = existing_html

        self._build_ui()
        if existing_html:
            self._load_existing(existing_html)
        else:
            self.editor.setHtml(
                "<p><b>Your Name</b><br>"
                "Title / Role<br>"
                "Company Name | +91-0000000000<br>"
                "www.yourcompany.com</p>"
            )
        self._update_preview()

    def signature_html(self) -> str:
        return self._result_html

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(8)

        # Row 1: Company Logo Controls
        logo_row = QHBoxLayout()
        pick_logo_btn = QPushButton("Add / Change Company Logo")
        pick_logo_btn.clicked.connect(self._pick_logo)
        rem_logo_btn = QPushButton("Remove Logo")
        rem_logo_btn.clicked.connect(self._remove_logo)

        self.logo_width_spin = QSpinBox()
        self.logo_width_spin.setRange(40, 420)
        self.logo_width_spin.setValue(160)
        self.logo_width_spin.setSuffix(" px")
        self.logo_width_spin.valueChanged.connect(self._update_preview)

        self.logo_pos_combo = QComboBox()
        self.logo_pos_combo.addItem("Logo Below Text", "below")
        self.logo_pos_combo.addItem("Logo Left of Text", "left")
        self.logo_pos_combo.addItem("Logo Above Text", "above")
        self.logo_pos_combo.currentIndexChanged.connect(self._update_preview)

        logo_row.addWidget(pick_logo_btn)
        logo_row.addWidget(rem_logo_btn)
        logo_row.addWidget(QLabel("Width:"))
        logo_row.addWidget(self.logo_width_spin)
        logo_row.addWidget(QLabel("Layout:"))
        logo_row.addWidget(self.logo_pos_combo)
        logo_row.addStretch()
        root.addLayout(logo_row)

        # Row 2: Character & Alignment Formatting Toolbar
        fmt_row = QHBoxLayout()
        self.font_combo = QFontComboBox()
        self.font_combo.currentFontChanged.connect(self._apply_font_family)

        self.size_spin = QSpinBox()
        self.size_spin.setRange(8, 36)
        self.size_spin.setValue(11)
        self.size_spin.setSuffix(" pt")
        self.size_spin.valueChanged.connect(self._apply_font_size)

        self.bold_btn = QPushButton("B")
        self.bold_btn.setCheckable(True)
        self.bold_btn.setFixedWidth(30)
        self.bold_btn.setStyleSheet("font-weight: 700;")
        self.bold_btn.clicked.connect(self._apply_bold)

        self.italic_btn = QPushButton("I")
        self.italic_btn.setCheckable(True)
        self.italic_btn.setFixedWidth(30)
        self.italic_btn.setStyleSheet("font-style: italic;")
        self.italic_btn.clicked.connect(self._apply_italic)

        self.underline_btn = QPushButton("U")
        self.underline_btn.setCheckable(True)
        self.underline_btn.setFixedWidth(30)
        self.underline_btn.setStyleSheet("text-decoration: underline;")
        self.underline_btn.clicked.connect(self._apply_underline)

        color_btn = QPushButton("Color")
        color_btn.clicked.connect(self._pick_color)

        align_left_btn = QPushButton("Left")
        align_left_btn.clicked.connect(lambda: self._apply_alignment(Qt.AlignmentFlag.AlignLeft))
        align_center_btn = QPushButton("Center")
        align_center_btn.clicked.connect(lambda: self._apply_alignment(Qt.AlignmentFlag.AlignCenter))
        align_right_btn = QPushButton("Right")
        align_right_btn.clicked.connect(lambda: self._apply_alignment(Qt.AlignmentFlag.AlignRight))
        align_just_btn = QPushButton("Justify")
        align_just_btn.clicked.connect(lambda: self._apply_alignment(Qt.AlignmentFlag.AlignJustify))

        fmt_row.addWidget(self.font_combo)
        fmt_row.addWidget(self.size_spin)
        fmt_row.addWidget(self.bold_btn)
        fmt_row.addWidget(self.italic_btn)
        fmt_row.addWidget(self.underline_btn)
        fmt_row.addWidget(color_btn)
        fmt_row.addWidget(QLabel("Align:"))
        fmt_row.addWidget(align_left_btn)
        fmt_row.addWidget(align_center_btn)
        fmt_row.addWidget(align_right_btn)
        fmt_row.addWidget(align_just_btn)
        fmt_row.addStretch()
        root.addLayout(fmt_row)

        # Row 3: Horizontal & Vertical Gap / Space Creator & Reducer
        gap_row = QHBoxLayout()
        gap_row.addWidget(QLabel("Horizontal Word Space:"))
        h_dec_btn = QPushButton("-")
        h_dec_btn.setFixedWidth(28)
        h_dec_btn.clicked.connect(lambda: self.h_gap_spin.setValue(self.h_gap_spin.value() - 1))
        self.h_gap_spin = QSpinBox()
        self.h_gap_spin.setRange(-2, 24)
        self.h_gap_spin.setValue(0)
        self.h_gap_spin.setSuffix(" px")
        self.h_gap_spin.valueChanged.connect(self._apply_h_gap)
        h_inc_btn = QPushButton("+")
        h_inc_btn.setFixedWidth(28)
        h_inc_btn.clicked.connect(lambda: self.h_gap_spin.setValue(self.h_gap_spin.value() + 1))

        gap_row.addWidget(h_dec_btn)
        gap_row.addWidget(self.h_gap_spin)
        gap_row.addWidget(h_inc_btn)

        gap_row.addSpacing(16)
        gap_row.addWidget(QLabel("Vertical Line/Para Gap:"))
        v_dec_btn = QPushButton("-")
        v_dec_btn.setFixedWidth(28)
        v_dec_btn.clicked.connect(lambda: self.v_gap_spin.setValue(self.v_gap_spin.value() - 1))
        self.v_gap_spin = QSpinBox()
        self.v_gap_spin.setRange(0, 30)
        self.v_gap_spin.setValue(4)
        self.v_gap_spin.setSuffix(" px")
        self.v_gap_spin.valueChanged.connect(self._apply_v_gap)
        v_inc_btn = QPushButton("+")
        v_inc_btn.setFixedWidth(28)
        v_inc_btn.clicked.connect(lambda: self.v_gap_spin.setValue(self.v_gap_spin.value() + 1))

        gap_row.addWidget(v_dec_btn)
        gap_row.addWidget(self.v_gap_spin)
        gap_row.addWidget(v_inc_btn)
        gap_row.addStretch()
        root.addLayout(gap_row)

        # Editor + Live Preview Splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        left_w = QWidget()
        l_layout = QVBoxLayout(left_w)
        l_layout.setContentsMargins(0, 0, 4, 0)
        l_layout.addWidget(QLabel("Signature Editor (select text to style/align):"))
        self.editor = QTextEdit()
        self.editor.textChanged.connect(self._update_preview)
        l_layout.addWidget(self.editor, 1)

        right_w = QWidget()
        r_layout = QVBoxLayout(right_w)
        r_layout.setContentsMargins(4, 0, 0, 0)
        r_layout.addWidget(QLabel("Live Preview:"))
        self.preview = QWebEngineView()
        self.preview.settings().setAttribute(
            QWebEngineSettings.WebAttribute.JavascriptEnabled, False
        )
        r_layout.addWidget(self.preview, 1)

        splitter.addWidget(left_w)
        splitter.addWidget(right_w)
        splitter.setSizes([450, 450])
        root.addWidget(splitter, 1)

        # Bottom Save / Cancel
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Signature")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._save_and_accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    def _merge_char_format(self, fmt: QTextCharFormat) -> None:
        cursor = self.editor.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        self.editor.mergeCurrentCharFormat(fmt)
        self._update_preview()

    def _apply_font_family(self, font: QFont) -> None:
        fmt = QTextCharFormat()
        fmt.setFontFamily(font.family())
        self._merge_char_format(fmt)

    def _apply_font_size(self, size_pt: int) -> None:
        fmt = QTextCharFormat()
        fmt.setFontPointSize(float(size_pt))
        self._merge_char_format(fmt)

    def _apply_bold(self, checked: bool) -> None:
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Weight.Bold if checked else QFont.Weight.Normal)
        self._merge_char_format(fmt)

    def _apply_italic(self, checked: bool) -> None:
        fmt = QTextCharFormat()
        fmt.setFontItalic(checked)
        self._merge_char_format(fmt)

    def _apply_underline(self, checked: bool) -> None:
        fmt = QTextCharFormat()
        fmt.setFontUnderline(checked)
        self._merge_char_format(fmt)

    def _pick_color(self) -> None:
        col = QColorDialog.getColor(self._text_color, self, "Select Text Color")
        if col.isValid():
            self._text_color = col
            fmt = QTextCharFormat()
            fmt.setForeground(col)
            self._merge_char_format(fmt)

    def _apply_alignment(self, alignment: Qt.AlignmentFlag) -> None:
        cursor = self.editor.textCursor()
        blk = QTextBlockFormat()
        blk.setAlignment(alignment)
        cursor.mergeBlockFormat(blk)
        self._update_preview()

    def _apply_h_gap(self, px: int) -> None:
        fmt = QTextCharFormat()
        fmt.setFontWordSpacing(float(px))
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            cursor.mergeCharFormat(fmt)
        self._update_preview()

    def _apply_v_gap(self, px: int) -> None:
        cursor = self.editor.textCursor()
        blk = QTextBlockFormat()
        blk.setTopMargin(float(px))
        blk.setBottomMargin(float(px))
        if cursor.hasSelection():
            cursor.mergeBlockFormat(blk)
        else:
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.mergeBlockFormat(blk)
        self._update_preview()

    def _pick_logo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Company Logo",
            "",
            "Images (*.png *.jpg *.jpeg *.gif *.webp *.svg)",
        )
        if path:
            self._logo_data_uri = _image_to_data_uri(path)
            self._update_preview()

    def _remove_logo(self) -> None:
        self._logo_data_uri = ""
        self._update_preview()

    def _load_existing(self, existing_html: str) -> None:
        soup = BeautifulSoup(existing_html, "html.parser")
        wrap = soup.find(attrs={"data-mailblast-sig": "1"})
        if wrap:
            layout_val = str(wrap.get("data-logo-layout") or "below")
            idx = self.logo_pos_combo.findData(layout_val)
            self.logo_pos_combo.setCurrentIndex(idx if idx >= 0 else 0)
            try:
                self.logo_width_spin.setValue(int(wrap.get("data-logo-width", 160)))
            except Exception:
                pass
            try:
                self.h_gap_spin.setValue(int(wrap.get("data-h-gap", 0)))
            except Exception:
                pass
            try:
                self.v_gap_spin.setValue(int(wrap.get("data-v-gap", 4)))
            except Exception:
                pass
            img = wrap.find("img")
            if img and img.get("src"):
                self._logo_data_uri = str(img["src"])
            txt_div = wrap.find(attrs={"data-sig-text": "1"})
            if txt_div:
                self.editor.setHtml("".join(str(c) for c in txt_div.contents))
                return
        self.editor.setHtml(existing_html)

    def _build_current_html(self) -> str:
        return build_signature_html(
            body_fragment_html=self.editor.toHtml(),
            logo_data_uri=self._logo_data_uri,
            logo_width=self.logo_width_spin.value(),
            logo_layout=str(self.logo_pos_combo.currentData() or "below"),
            h_word_gap_px=self.h_gap_spin.value(),
            v_line_gap_px=self.v_gap_spin.value(),
        )

    def _update_preview(self) -> None:
        sig_html = self._build_current_html()
        doc = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<style>html,body{margin:0;padding:12px;background:#fff;color:#1f1f1f;"
            "font-family:'Segoe UI',Arial,sans-serif;font-size:14px;}</style></head>"
            f"<body>{sig_html}</body></html>"
        )
        self.preview.setHtml(doc)

    def _save_and_accept(self) -> None:
        self._result_html = self._build_current_html()
        self.accept()

    def done(self, result: int) -> None:
        self.preview.setHtml("")
        self.preview.deleteLater()
        super().done(result)

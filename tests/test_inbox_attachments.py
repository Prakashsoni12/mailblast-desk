"""Tests for inline attachment display in InboxView reading pane."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QWidget

import mailblast.ui.views.inbox_view as inbox_view_mod
import mailblast.ui.views.mail_detail_dialog as detail_dlg_mod
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.message_repo import MessageRepository
from mailblast.ui.views.inbox_view import InboxView
from mailblast.ui.views.mail_detail_dialog import MailDetailDialog


class _DummyWebSettings:
    def setAttribute(self, *_args) -> None:
        pass


class _DummyWebView(QWidget):
    def settings(self) -> _DummyWebSettings:
        return _DummyWebSettings()

    def setHtml(self, _html: str) -> None:
        pass

    def findText(self, *_args) -> None:
        pass


def _get_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_inbox_view_shows_attachments_in_reader_pane(tmp_path: Path, monkeypatch) -> None:
    _get_app()
    monkeypatch.setattr(inbox_view_mod, "QWebEngineView", _DummyWebView)
    db = Database(tmp_path / "test.db")
    db.initialize()

    acc_repo = AccountRepository(db)
    acc = acc_repo.save(
        Account(
            id=None,
            label="SM Vibration",
            display_name="SM Vibration",
            email="info@smvibration.com",
            username="info@smvibration.com",
            provider_preset="custom",
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_security="starttls",
            imap_host="imap.example.com",
            imap_port=993,
            imap_security="ssl",
        )
    )
    assert acc.id is not None

    msg_repo = MessageRepository(db)
    inbox = msg_repo.upsert_folder(acc.id, "INBOX")

    m_with_att = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=101,
        message_id="<101@example.com>",
        in_reply_to="",
        subject="Client Proposal",
        sender="Client <client@example.com>",
        recipients_to="info@smvibration.com",
        recipients_cc="",
        body_text="See attached PDF and image.",
        body_html="<p>See attached PDF and image.</p>",
        date_utc="2027-01-01T10:00:00+00:00",
        is_read=False,
        is_bounce=False,
        has_attachments=True,
    )
    assert m_with_att is not None

    pdf_file = tmp_path / "proposal.pdf"
    pdf_file.write_bytes(b"%PDF-1.4")
    img_file = tmp_path / "diagram.png"
    img_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    wrd_file = tmp_path / "~WRD0001.jpg"
    wrd_file.write_bytes(b"junk")
    sig_img_file = tmp_path / "image001.jpg"
    sig_img_file.write_bytes(b"junk")
    theme_file = tmp_path / "themedata.thmx"
    theme_file.write_bytes(b"junk")
    xlsx_file = tmp_path / "report.xlsx"
    xlsx_file.write_bytes(b"PK")
    docx_file = tmp_path / "contract.docx"
    docx_file.write_bytes(b"PK")
    msg_repo.save_attachments(
        m_with_att,
        [
            ("~WRD0001.jpg", "image/jpeg", 4, str(wrd_file)),
            ("image001.jpg", "image/jpeg", 4, str(sig_img_file)),
            ("themedata.thmx", "application/octet-stream", 4, str(theme_file)),
            ("proposal.pdf", "application/pdf", 8, str(pdf_file)),
            ("diagram.png", "image/png", 8, str(img_file)),
            ("report.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", 2, str(xlsx_file)),
            ("contract.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 2, str(docx_file)),
        ],
    )

    m_no_att = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=102,
        message_id="<102@example.com>",
        in_reply_to="",
        subject="Plain Text",
        sender="Client <client@example.com>",
        recipients_to="info@smvibration.com",
        recipients_cc="",
        body_text="No attachments here.",
        body_html="",
        date_utc="2027-01-01T11:00:00+00:00",
        is_read=False,
        is_bounce=False,
        has_attachments=False,
    )
    assert m_no_att is not None

    view = InboxView(db)
    # Select message with attachments
    for i in range(view.msg_list.count()):
        item = view.msg_list.item(i)
        if item and item.data(0x0100) == m_with_att:  # Qt.ItemDataRole.UserRole
            view.msg_list.setCurrentItem(item)
            break

    assert not view.att_container.isHidden()
    # Initially collapsed: only 2 attachment cards visible, plus "Show all 4 attachments"
    cards = [
        w for w in view._att_cards_wrap.findChildren(QFrame)
        if w.parent() is view._att_cards_wrap
    ]
    assert len(cards) == 2
    assert not view._att_toggle_btn.isHidden()
    assert "4 attachments" in view._att_toggle_btn.text()
    assert not view._att_save_all_btn.isHidden()

    # Expand to see all 4 real attachments (inline junk filtered out)
    view._att_toggle_btn.click()
    cards = [
        w for w in view._att_cards_wrap.findChildren(QFrame)
        if w.parent() is view._att_cards_wrap
    ]
    assert len(cards) == 4
    tooltips = " ".join(lbl.toolTip() for lbl in view._att_cards_wrap.findChildren(QLabel))
    assert "~WRD0001.jpg" not in tooltips
    assert "image001.jpg" not in tooltips
    assert "themedata.thmx" not in tooltips
    assert "proposal.pdf" in tooltips
    assert "diagram.png" in tooltips
    assert "report.xlsx" in tooltips
    assert "contract.docx" in tooltips

    # Select message without attachments -> bar hides
    for i in range(view.msg_list.count()):
        item = view.msg_list.item(i)
        if item and item.data(0x0100) == m_no_att:
            view.msg_list.setCurrentItem(item)
            break

    assert view.att_container.isHidden()


def test_mail_detail_dialog_stays_compact_with_many_long_attachments(tmp_path: Path, monkeypatch) -> None:
    _get_app()
    monkeypatch.setattr(detail_dlg_mod, "QWebEngineView", _DummyWebView)
    db = Database(tmp_path / "test_popup.db")
    db.initialize()

    acc_repo = AccountRepository(db)
    acc = acc_repo.save(
        Account(
            id=None,
            label="SM Vibration",
            display_name="SM Vibration",
            email="info@smvibration.com",
            username="info@smvibration.com",
            provider_preset="custom",
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_security="starttls",
            imap_host="imap.example.com",
            imap_port=993,
            imap_security="ssl",
        )
    )
    assert acc.id is not None
    msg_repo = MessageRepository(db)
    inbox = msg_repo.upsert_folder(acc.id, "INBOX")

    mid = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=201,
        message_id="<201@example.com>",
        in_reply_to="",
        subject="Very Long Attachments Test",
        sender="Client <client@example.com>",
        recipients_to="info@smvibration.com",
        recipients_cc="",
        body_text="Hello",
        body_html="<p>Hello</p>",
        date_utc="2027-01-01T10:00:00+00:00",
        is_read=False,
        is_bounce=False,
        has_attachments=True,
    )
    assert mid is not None

    att_records = []
    for idx in range(1, 5):
        p = tmp_path / f"Very_Long_Attachment_Name_For_Testing_Popup_Width_{idx}.pdf"
        p.write_bytes(b"%PDF-1.4")
        att_records.append((p.name, "application/pdf", 8, str(p)))
    msg_repo.save_attachments(mid, att_records)

    msg = msg_repo.get_message(mid)
    assert msg is not None
    dlg = MailDetailDialog(db, msg)
    dlg.adjustSize()
    # Popup width should not expand beyond its normal window width
    assert dlg.width() <= 960
    cards = [
        w for w in dlg._att_cards_wrap.findChildren(QFrame)
        if w.parent() is dlg._att_cards_wrap
    ]
    assert len(cards) == 2
    assert "4 attachments" in dlg._att_toggle_btn.text()

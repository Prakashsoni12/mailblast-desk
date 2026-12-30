"""Tests for Pin/Star/Flag markers, Starred/Flagged folders, Global Search, and Find & Replace."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from PySide6.QtWidgets import QApplication, QTableWidget, QTableWidgetItem, QTextEdit

from mailblast.core.categorizer import classify_email_category
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.message_repo import MessageRepository
from mailblast.ui.views.inbox_view import InboxView
from mailblast.ui.widgets.find_replace_bar import FindReplaceBar


def _get_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _make_account(acc_repo: AccountRepository) -> Account:
    return acc_repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Work",
            email="me@company.com",
            username="me@company.com",
            provider_preset="custom",
            smtp_host="smtp.company.com",
            smtp_port=587,
            smtp_security="STARTTLS",
            imap_host="imap.company.com",
            imap_port=993,
            imap_security="SSL",
        ),
        secret="pw",
    )


def test_pin_star_flag_folders_and_global_search(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    db = Database(db_path=tmp_path / "markers.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)

    inbox = msg_repo.upsert_folder(acc.id, "INBOX")
    sent = msg_repo.upsert_folder(acc.id, "Sent")
    spam = msg_repo.upsert_folder(acc.id, "Spam")

    m_old = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=1,
        message_id="<1@ex.com>",
        in_reply_to="",
        subject="Older Important Proposal",
        sender="client@acme.com",
        recipients_to="me@company.com",
        recipients_cc="",
        body_text="Vibration analysis quote",
        body_html="",
        date_utc="2026-12-20T10:00:00Z",
        is_read=True,
        is_bounce=False,
        has_attachments=False,
    )
    m_new = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=2,
        message_id="<2@ex.com>",
        in_reply_to="",
        subject="Newer Newsletter",
        sender="news@example.com",
        recipients_to="me@company.com",
        recipients_cc="",
        body_text="Weekly digest",
        body_html="",
        date_utc="2026-12-22T10:00:00Z",
        is_read=False,
        is_bounce=False,
        has_attachments=False,
    )
    m_sent = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=sent.id,
        uid=3,
        message_id="<3@ex.com>",
        in_reply_to="",
        subject="Sent Vibration Report",
        sender="me@company.com",
        recipients_to="client@acme.com",
        recipients_cc="",
        body_text="Attached vibration report",
        body_html="",
        date_utc="2026-12-21T10:00:00Z",
        is_read=True,
        is_bounce=False,
        has_attachments=False,
    )
    m_spam = msg_repo.insert_message(
        account_id=acc.id,
        folder_id=spam.id,
        uid=4,
        message_id="<4@ex.com>",
        in_reply_to="",
        subject="Spam Vibration Promo",
        sender="spam@promo.com",
        recipients_to="me@company.com",
        recipients_cc="",
        body_text="Buy now",
        body_html="",
        date_utc="2026-12-21T09:00:00Z",
        is_read=False,
        is_bounce=False,
        has_attachments=False,
    )

    # Pin the older inbox message -> should appear FIRST in inbox
    assert msg_repo.toggle_message_marker(m_old, "is_pinned") is True
    inbox_msgs = msg_repo.list_messages(account_id=acc.id, role="inbox")
    assert [m.id for m in inbox_msgs] == [m_old, m_new]

    # Star m_new -> appears in Starred folder
    assert msg_repo.toggle_message_marker(m_new, "is_starred") is True
    starred = msg_repo.list_messages(account_id=acc.id, role="starred")
    assert [m.id for m in starred] == [m_new]

    # Flag m_sent -> appears in Flagged folder
    assert msg_repo.toggle_message_marker(m_sent, "is_flagged") is True
    flagged = msg_repo.list_messages(account_id=acc.id, role="flagged")
    assert [m.id for m in flagged] == [m_sent]

    # Global search across all folders for "vibration"
    hits = msg_repo.list_messages(account_id=acc.id, role="all", search_query="vibration")
    hit_ids = {m.id for m in hits}
    assert hit_ids == {m_old, m_sent, m_spam}
    assert any(m.folder_role == "sent" for m in hits)
    assert any(m.folder_role == "spam" for m in hits)


def test_schema_migration_adds_marker_columns_to_existing_db(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
        CREATE TABLE accounts (id INTEGER PRIMARY KEY, label TEXT, display_name TEXT, email TEXT UNIQUE, username TEXT, smtp_host TEXT);
        CREATE TABLE folders (id INTEGER PRIMARY KEY, account_id INTEGER, remote_name TEXT, role TEXT, uid_validity INTEGER, last_uid INTEGER DEFAULT 0);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            folder_id INTEGER NOT NULL,
            uid INTEGER,
            message_id TEXT,
            in_reply_to TEXT,
            subject TEXT,
            sender TEXT,
            recipients_to TEXT,
            recipients_cc TEXT,
            body_text TEXT,
            body_html TEXT,
            date_utc TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            is_bounce INTEGER NOT NULL DEFAULT 0,
            has_attachments INTEGER NOT NULL DEFAULT 0,
            campaign_id INTEGER
        );
        INSERT INTO schema_migrations (version, applied_at) VALUES (1, '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    Database(db_path=db_path)
    check = sqlite3.connect(db_path)
    cols = {r[1] for r in check.execute("PRAGMA table_info(messages)").fetchall()}
    check.close()
    assert {"is_pinned", "is_starred", "is_flagged"}.issubset(cols)


def test_find_replace_bar_on_text_edit_and_table() -> None:
    _get_qapp()
    editor = QTextEdit()
    editor.setPlainText("<p>Hello {{Name}}</p><p>Welcome to {{City}}, {{Name}}!</p>")
    bar = FindReplaceBar(editor, allow_replace=True)

    bar.find_edit.setText("{{Name}}")
    assert bar.find_next() is True
    assert editor.textCursor().selectedText() == "{{Name}}"

    bar.replace_edit.setText("{{FullName}}")
    assert bar.replace_one() is True
    assert "{{FullName}}" in editor.toPlainText()

    bar.find_edit.setText("{{FullName}}")
    bar.replace_edit.setText("{{Name}}")
    replaced = bar.replace_all()
    assert replaced == 1
    assert editor.toPlainText().count("{{Name}}") == 2

    # Table search
    tbl = QTableWidget(2, 2)
    tbl.setItem(0, 0, QTableWidgetItem("Sales"))
    tbl.setItem(0, 1, QTableWidgetItem("sales@acme.com"))
    tbl.setItem(1, 0, QTableWidgetItem("Support"))
    tbl.setItem(1, 1, QTableWidgetItem("help@acme.com"))
    tbar = FindReplaceBar([tbl], allow_replace=False)
    tbar.find_edit.setText("help@acme")
    assert tbar.find_next() is True
    assert tbl.currentRow() == 1
    assert tbl.currentColumn() == 1


def test_email_categorizer_and_unread_counts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    assert classify_email_category("posts@mail.instagram.com", "See what was shared", "") == "social"
    assert classify_email_category("deals@shop.com", "50% Off Flash Sale", "Unsubscribe here", has_list_unsubscribe=True) == "promotions"
    assert classify_email_category("billing@bank.com", "Your Invoice #102", "Payment receipt") == "updates"
    assert classify_email_category("sales@client.com", "RFQ for Vibration Analysis", "Please share quote") == "primary"

    db = Database(db_path=tmp_path / "cats.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)
    inbox = msg_repo.upsert_folder(acc.id, "INBOX")

    msg_repo.insert_message(
        account_id=acc.id, folder_id=inbox.id, uid=1, message_id="<c1@ex.com>", in_reply_to="",
        subject="RFQ", sender="buyer@co.com", recipients_to="me@company.com", recipients_cc="",
        body_text="Quote please", body_html="", date_utc="2026-12-23T10:00:00Z",
        is_read=False, is_bounce=False, has_attachments=False, category="primary",
    )
    msg_repo.insert_message(
        account_id=acc.id, folder_id=inbox.id, uid=2, message_id="<c2@ex.com>", in_reply_to="",
        subject="Sale", sender="deals@shop.com", recipients_to="me@company.com", recipients_cc="",
        body_text="50% off", body_html="", date_utc="2026-12-23T11:00:00Z",
        is_read=False, is_bounce=False, has_attachments=False, category="promotions",
    )
    msg_repo.insert_message(
        account_id=acc.id, folder_id=inbox.id, uid=3, message_id="<c3@ex.com>", in_reply_to="",
        subject="Instagram", sender="posts@mail.instagram.com", recipients_to="me@company.com", recipients_cc="",
        body_text="Shared", body_html="", date_utc="2026-12-23T12:00:00Z",
        is_read=True, is_bounce=False, has_attachments=False, category="social",
    )

    counts = msg_repo.get_unread_category_counts(account_id=acc.id)
    assert counts["primary"] == 1
    assert counts["promotions"] == 1
    assert counts.get("social", 0) == 0

    assert len(msg_repo.list_messages(account_id=acc.id, role="inbox", category="promotions")) == 1
    assert len(msg_repo.list_messages(account_id=acc.id, role="inbox", category="primary")) == 1

    # Headless InboxView Select-All + category filter check
    class _DummyWebSettings:
        def setAttribute(self, *_args) -> None:
            pass

    class _DummyWebView(QTextEdit):
        def settings(self):
            return _DummyWebSettings()

        def findText(self, *_args) -> None:
            pass

    monkeypatch.setattr("mailblast.ui.views.inbox_view.QWebEngineView", _DummyWebView)
    _get_qapp()
    view = InboxView(db)
    assert view.msg_list.count() == 3
    view.select_all_check.setChecked(True)
    assert view._checked_count() == 3
    view.select_all_check.setChecked(False)
    assert view._checked_count() == 0
    view._cat_buttons["promotions"].click()
    assert view.msg_list.count() == 1


def test_attachments_persist_list_and_os_open(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    monkeypatch.setattr("mailblast.workers.imap_worker.get_attachments_dir", lambda: tmp_path / "atts")

    from types import SimpleNamespace
    from mailblast.workers.imap_worker import persist_msg_attachments
    from mailblast.ui.views.mail_detail_dialog import open_file_in_os, MailDetailDialog

    db = Database(db_path=tmp_path / "atts.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)
    inbox = msg_repo.upsert_folder(acc.id, "INBOX")

    mid = msg_repo.insert_message(
        account_id=acc.id, folder_id=inbox.id, uid=10, message_id="<a10@ex.com>", in_reply_to="",
        subject="Quote PDF", sender="vendor@co.com", recipients_to="me@company.com", recipients_cc="",
        body_text="See attached PDF", body_html="", date_utc="2026-12-24T08:00:00Z",
        is_read=False, is_bounce=False, has_attachments=True,
    )
    fake_msg = SimpleNamespace(
        attachments=[
            SimpleNamespace(filename="quote:2026.pdf", content_type="application/pdf", payload=b"%PDF-1.4 test"),
            SimpleNamespace(filename="diagram.png", content_type="image/png", payload=b"\x89PNG"),
        ]
    )
    saved_count = persist_msg_attachments(mid, fake_msg, msg_repo)
    assert saved_count == 2

    atts = msg_repo.list_attachments(mid)
    assert len(atts) == 2
    assert atts[0].filename == "quote_2026.pdf"
    assert Path(atts[0].local_path).is_file()
    assert atts[0].size_bytes == len(b"%PDF-1.4 test")

    opened: list[str] = []
    monkeypatch.setattr("mailblast.ui.views.mail_detail_dialog.os.startfile", lambda p: opened.append(p), raising=False)
    assert open_file_in_os(atts[0].local_path) is True
    assert opened == [atts[0].local_path]

    # Headless MailDetailDialog renders attachment buttons
    class _DummyWebSettings:
        def setAttribute(self, *_args) -> None:
            pass

    class _DummyWebView(QTextEdit):
        def settings(self):
            return _DummyWebSettings()

        def findText(self, *_args) -> None:
            pass

    monkeypatch.setattr("mailblast.ui.views.mail_detail_dialog.QWebEngineView", _DummyWebView)
    _get_qapp()
    msg_obj = msg_repo.get_message(mid)
    dlg = MailDetailDialog(db, msg_obj)
    assert dlg.att_container.isHidden() is False
    assert dlg.att_layout.count() >= 3


def test_resolve_cid_signature_images_and_signature_builder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    from types import SimpleNamespace
    from mailblast.workers.imap_worker import resolve_cid_images
    from mailblast.ui.views.signature_dialog import SignatureDialog, build_signature_html

    fake_msg = SimpleNamespace(
        attachments=[
            SimpleNamespace(
                content_id="<sig_logo_01@corp.com>",
                content_type="image/png",
                filename="logo.png",
                payload=b"\x89PNG\r\n",
            )
        ]
    )
    html_in = '<p>Best regards,</p><img src="cid:sig_logo_01@corp.com" alt="Logo">'
    resolved = resolve_cid_images(html_in, fake_msg)
    assert "cid:" not in resolved
    assert "data:image/png;base64," in resolved

    # Signature HTML builder with logo + H/V spacing
    sig = build_signature_html(
        body_fragment_html="<html><body><p><b>Jane Doe</b></p></body></html>",
        logo_data_uri="data:image/png;base64,iVBORw0KGgo=",
        logo_width=180,
        logo_layout="left",
        h_word_gap_px=4,
        v_line_gap_px=8,
    )
    assert "word-spacing:4px" in sig
    assert "width='180'" in sig
    assert "data-logo-layout='left'" in sig

    # Account signature persistence
    db = Database(db_path=tmp_path / "sig.db")
    acc_repo = AccountRepository(db)
    acc = _make_account(acc_repo)
    acc_repo.update_signature(acc.id, sig)
    loaded = acc_repo.get_by_id(acc.id)
    assert loaded is not None
    assert loaded.signature_html == sig

    # Headless SignatureDialog controls
    class _DummyWebSettings:
        def setAttribute(self, *_args) -> None:
            pass

    class _DummyWebView(QTextEdit):
        def settings(self):
            return _DummyWebSettings()

    monkeypatch.setattr("mailblast.ui.views.signature_dialog.QWebEngineView", _DummyWebView)
    _get_qapp()
    sdlg = SignatureDialog(existing_html=sig)
    sdlg.h_gap_spin.setValue(6)
    sdlg.v_gap_spin.setValue(10)
    sdlg._save_and_accept()
    assert "word-spacing:6px" in sdlg.signature_html()

    # Default logo layout should place logo BELOW signature text
    below_sig = build_signature_html(
        body_fragment_html="<html><body><p>Regards</p></body></html>",
        logo_data_uri="data:image/png;base64,iVBORw0KGgo=",
    )
    assert below_sig.index("Regards") < below_sig.index("<img ")


def test_calendar_repository_and_campaign_history_modes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    from mailblast.core.validator import ValidatedRecipient
    from mailblast.db.repositories.calendar_repo import CalendarRepository
    from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
    from mailblast.ui.views.calendar_view import CalendarView
    from mailblast.ui.views.campaigns_view import CampaignsView

    db = Database(db_path=tmp_path / "cal_camp.db")
    acc = _make_account(AccountRepository(db))
    cal_repo = CalendarRepository(db)
    camp_repo = CampaignRepository(db)

    ev = cal_repo.add_event("2026-12-24", "Call Acme Corp", "11:00", "Follow up on quote")
    assert ev.id is not None
    assert "2026-12-24" in cal_repo.list_dates_with_events()
    assert len(cal_repo.list_by_date("2026-12-24")) == 1
    cal_repo.delete_event(ev.id)
    assert cal_repo.list_by_date("2026-12-24") == []

    # Create a campaign with 1 sent and 1 bounced recipient
    camp = camp_repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc.id,
            template_id=None,
            name="Dec Outreach",
            subject_tpl="Hi",
            html_body="<p>Hi</p>",
            status="completed",
        ),
        [
            ValidatedRecipient(email="ok@example.com", name="OK", custom_fields={}),
            ValidatedRecipient(email="bad@example.com", name="Bad", custom_fields={}),
        ],
    )
    r1 = camp_repo.claim_next_queued(camp.id)
    camp_repo.mark_sent(r1.id, acc.id, "<ok@ex>")
    r2 = camp_repo.claim_next_queued(camp.id)
    camp_repo.mark_sent(r2.id, acc.id, "<bad@ex>")
    with db.session() as conn:
        conn.execute(
            "UPDATE campaign_recipients SET status = 'bounced', bounce_reason = '550 unknown' WHERE id = ?",
            (r2.id,),
        )

    _get_qapp()
    cal_view = CalendarView(db)
    cal_view.refresh_calendar()

    cview = CampaignsView(db)
    cview.set_view_mode("delivered")
    assert cview.camp_table.rowCount() == 1
    assert cview.rec_table.rowCount() == 1  # only ok@example.com

    cview.set_view_mode("bounced")
    assert cview.camp_table.rowCount() == 1
    assert cview.rec_table.rowCount() == 1  # only bad@example.com

    camp_repo.delete_campaign(camp.id)
    cview.set_view_mode("history")
    assert cview.camp_table.rowCount() == 0


def test_outlook_style_reader_card_ui(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("mailblast.db.repositories.account_repo.save_account_secret", lambda *_: None)
    from mailblast.ui.views.mail_detail_dialog import format_reader_date, format_sender_html

    assert "<b>Microsoft</b>&lt;microsoft-noreply@microsoft.com&gt;" == format_sender_html(
        "Microsoft <microsoft-noreply@microsoft.com>"
    )
    formatted_dt = format_reader_date("2026-10-28T18:18:00Z")
    assert "2026" in formatted_dt and ("AM" in formatted_dt or "PM" in formatted_dt)

    db = Database(db_path=tmp_path / "reader.db")
    acc = _make_account(AccountRepository(db))
    msg_repo = MessageRepository(db)
    inbox = msg_repo.upsert_folder(acc.id, "INBOX")
    msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=1,
        message_id="<copilot@microsoft.com>",
        in_reply_to="",
        subject="Keep your Copilot history: Sign in by December 31, 2026",
        sender="Microsoft <microsoft-noreply@microsoft.com>",
        recipients_to="You",
        recipients_cc="",
        body_text="Sign in to Copilot to keep your history",
        body_html="<h1>Sign in to Copilot to keep your history</h1>",
        date_utc="2026-10-28T18:18:00Z",
        is_read=False,
        is_bounce=False,
        has_attachments=False,
    )

    class _DummyWebSettings:
        def setAttribute(self, *_args) -> None:
            pass

    class _DummyWebView(QTextEdit):
        def settings(self):
            return _DummyWebSettings()

        def findText(self, *_args) -> None:
            pass

    monkeypatch.setattr("mailblast.ui.views.inbox_view.QWebEngineView", _DummyWebView)
    _get_qapp()
    view = InboxView(db)
    assert view.reader_stack.currentIndex() == 0
    assert not view.empty_icon_lbl.pixmap().isNull()
    assert view.card_header.isHidden() is True
    assert view.msg_list.count() == 1

    view.msg_list.setCurrentRow(0)
    assert view.reader_stack.currentIndex() == 1
    assert view.card_header.isHidden() is False
    assert view.msg_header_lbl.text() == "Keep your Copilot history: Sign in by December 31, 2026"
    assert view.avatar_lbl.text() == "MI"
    assert "Microsoft" in view.sender_lbl.text()
    assert "To: You" in view.recipient_lbl.text()
    assert "2026" in view.date_lbl.text()
    assert not view.reply_btn.icon().isNull()
    assert not view.forward_btn.icon().isNull()
    assert view.rec_toggle_btn.isHidden() is True

    # Long Cc list collapses to 1 line with Show all / Hide toggle
    cc_many = ", ".join(f"user{i}@example.com" for i in range(1, 16))
    msg_repo.insert_message(
        account_id=acc.id,
        folder_id=inbox.id,
        uid=2,
        message_id="<cc@example.com>",
        in_reply_to="",
        subject="Many CC",
        sender="mtptirodaonm@powermech.net",
        recipients_to="contact@smvibration.com",
        recipients_cc=cc_many,
        body_text="Dear Sir,",
        body_html="",
        date_utc="2026-12-25T04:36:00Z",
        is_read=False,
        is_bounce=False,
        has_attachments=False,
    )
    view.refresh_messages()
    view.msg_list.setCurrentRow(0)
    assert "(+14)" in view.recipient_lbl.text()
    assert "user15@example.com" not in view.recipient_lbl.text()
    assert view.rec_toggle_btn.isHidden() is False
    view.rec_toggle_btn.click()
    assert "user15@example.com" in view.recipient_lbl.text()
    assert view.rec_toggle_btn.text() == "Hide"
    view.rec_toggle_btn.click()
    assert "user15@example.com" not in view.recipient_lbl.text()

    view._clear_reader()
    assert view.card_header.isHidden() is True
    assert view.msg_header_lbl.text() == "Select a message to read"

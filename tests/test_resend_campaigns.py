"""Tests for one-click Resend of selected recipient mails and multi-selected campaigns."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel
from PySide6.QtWidgets import QApplication

from mailblast.core.validator import ValidatedRecipient
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.campaign_repo import Campaign, CampaignRepository
from mailblast.ui.views.campaigns_view import CampaignsView


def _get_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _seed_account(db: Database) -> int:
    repo = AccountRepository(db)
    acc = repo.save(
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
    return acc.id


def test_create_resend_campaign_selected_and_full(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    db.initialize()
    acc_id = _seed_account(db)
    repo = CampaignRepository(db)

    c = repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc_id,
            template_id=None,
            name="New Year 2027",
            subject_tpl="Happy New Year {{Name}}",
            html_body="<p>Hi {{Name}}</p>",
            status="completed",
        ),
        [
            ValidatedRecipient(email="a@example.com", name="Alice", custom_fields={"Name": "Alice"}, status="sent"),
            ValidatedRecipient(email="b@example.com", name="Bob", custom_fields={"Name": "Bob"}, status="sent"),
        ],
    )
    assert c.id is not None
    recs = repo.list_recipients(c.id)

    # Partial resend (only Alice)
    partial = repo.create_resend_campaign(c.id, recipient_ids=[recs[0].id])
    assert partial is not None and partial.id is not None
    assert partial.name == "New Year 2027 (Resend)"
    partial_recs = repo.list_recipients(partial.id)
    assert [r.email for r in partial_recs] == ["a@example.com"]
    assert partial_recs[0].status == "queued"

    # Full resend (all recipients)
    full = repo.create_resend_campaign(c.id)
    assert full is not None and full.id is not None
    full_recs = repo.list_recipients(full.id)
    assert [r.email for r in full_recs] == ["a@example.com", "b@example.com"]
    assert all(r.status == "queued" for r in full_recs)


def test_campaigns_view_one_click_resend_single_mail_and_multi_campaigns(tmp_path: Path) -> None:
    _get_app()
    db = Database(tmp_path / "test.db")
    db.initialize()
    acc_id = _seed_account(db)
    repo = CampaignRepository(db)

    c1 = repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc_id,
            template_id=None,
            name="Camp 1",
            subject_tpl="S1",
            html_body="<p>1</p>",
            status="completed",
        ),
        [
            ValidatedRecipient(email="one@example.com", name="One", custom_fields={}, status="sent"),
            ValidatedRecipient(email="two@example.com", name="Two", custom_fields={}, status="sent"),
        ],
    )
    c2 = repo.create_campaign(
        Campaign(
            id=None,
            account_id=acc_id,
            template_id=None,
            name="Camp 2",
            subject_tpl="S2",
            html_body="<p>2</p>",
            status="completed",
        ),
        [
            ValidatedRecipient(email="three@example.com", name="Three", custom_fields={}, status="sent"),
        ],
    )

    view = CampaignsView(db)
    started: list[int] = []
    view._start_worker = lambda cid: started.append(cid)  # type: ignore[method-assign]
    view.set_view_mode("sent")

    # 1) Select 1 recipient in rec_table and click Resend
    view.camp_table.selectRow(0)  # Camp 2 (newest)
    view.rec_table.selectRow(0)
    view.resend_btn.click()
    assert len(started) == 1
    resent_single = repo.get_campaign(started[0])
    assert resent_single is not None
    assert resent_single.name == "Camp 2 (Resend)"

    # 2) Clear rec selection, multi-select both Camp 2 and Camp 1, and click Resend
    started.clear()
    view.set_view_mode("sent")
    view.rec_table.clearSelection()
    sel_model = view.camp_table.selectionModel()
    sel_model.clearSelection()
    for row_idx in range(view.camp_table.rowCount()):
        item = view.camp_table.item(row_idx, 0)
        if item and item.text() in ("Camp 1", "Camp 2"):
            sel_model.select(
                view.camp_table.model().index(row_idx, 0),
                QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
            )

    view.resend_btn.click()
    assert len(started) == 1
    assert len(view._pending_resend_campaign_ids) == 1

    # Simulate first campaign finishing -> next queued resend starts automatically
    view._on_campaign_finished(started[0], "completed", "Done")
    assert len(started) == 2
    assert c1.id is not None and c2.id is not None

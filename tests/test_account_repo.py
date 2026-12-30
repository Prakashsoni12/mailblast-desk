"""Tests for AccountRepository and SQLite schema initialization."""

from __future__ import annotations

from pathlib import Path

from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository


def test_account_crud_and_default_selection(tmp_path: Path, monkeypatch) -> None:
    saved_secrets: dict[int, str] = {}
    monkeypatch.setattr(
        "mailblast.db.repositories.account_repo.save_account_secret",
        lambda aid, sec: saved_secrets.__setitem__(aid, sec),
    )
    monkeypatch.setattr(
        "mailblast.db.repositories.account_repo.delete_account_secret",
        lambda aid: saved_secrets.pop(aid, None),
    )

    db = Database(db_path=tmp_path / "test.db")
    repo = AccountRepository(db)

    acc1 = repo.save(
        Account(
            id=None,
            label="Work",
            display_name="Alice",
            email="Alice@Company.com",
            username="alice@company.com",
            provider_preset="custom",
            smtp_host="smtp.company.com",
            smtp_port=587,
            smtp_security="STARTTLS",
            imap_host="imap.company.com",
            imap_port=993,
            imap_security="SSL",
            daily_limit=300,
        ),
        secret="app-pass-1",
    )
    assert acc1.id is not None
    assert acc1.is_default is True
    assert saved_secrets[acc1.id] == "app-pass-1"

    acc2 = repo.save(
        Account(
            id=None,
            label="Gmail",
            display_name="Alice G",
            email="alice@gmail.com",
            username="alice@gmail.com",
            provider_preset="gmail",
            smtp_host="smtp.gmail.com",
            smtp_port=587,
            smtp_security="STARTTLS",
            imap_host="imap.gmail.com",
            imap_port=993,
            imap_security="SSL",
            is_default=True,
        ),
        secret="app-pass-2",
    )
    assert acc2.is_default is True

    all_accounts = repo.list_all()
    assert len(all_accounts) == 2
    assert all_accounts[0].id == acc2.id
    assert all_accounts[0].is_default is True
    assert all_accounts[1].is_default is False

    repo.delete(acc1.id)
    assert acc1.id not in saved_secrets
    assert len(repo.list_all()) == 1

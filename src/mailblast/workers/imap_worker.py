"""Background IMAP sync worker using imap-tools with UID-diff backfill."""

from __future__ import annotations

import base64
import gc
import re
import ssl
from datetime import timezone
from pathlib import Path

from imap_tools import AND, MailBox, MailBoxStartTls, MailBoxUnencrypted
from PySide6.QtCore import QThread, Signal

from mailblast.config.settings import get_attachments_dir
from mailblast.core.bounce_parser import parse_bounce_message
from mailblast.core.categorizer import classify_email_category
from mailblast.core.security import get_account_secret, sanitize_email_html
from mailblast.db.connection import Database
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.message_repo import Folder, MessageRepository, normalize_folder_role


_SAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def resolve_cid_images(html: str, msg) -> str:
    """Replace cid:... inline image references with base64 data URIs so signature logos render."""
    if not html or "cid:" not in html.lower():
        return html
    atts = getattr(msg, "attachments", None) or []
    cid_map: dict[str, str] = {}
    for att in atts:
        raw_cid = str(getattr(att, "content_id", "") or "").strip().strip("<>").lower()
        if not raw_cid:
            continue
        mime_type = str(getattr(att, "content_type", "") or "").split(";")[0].strip().lower()
        if not mime_type.startswith("image/"):
            continue
        payload = getattr(att, "payload", b"") or b""
        if isinstance(payload, str):
            payload = payload.encode("utf-8", errors="replace")
        if payload:
            b64 = base64.b64encode(payload).decode("ascii")
            cid_map[raw_cid] = f"data:{mime_type};base64,{b64}"
    if not cid_map:
        return html

    def _repl(match: re.Match[str]) -> str:
        key = match.group(1).strip().strip("<>").lower()
        return cid_map.get(key, match.group(0))

    return re.sub(r"cid:([^\s\"'<>)]+)", _repl, html, flags=re.IGNORECASE)


def _is_inline_cid_image(att, html_body: str = "") -> bool:
    """Return True if an attachment is an inline CID image already embedded in HTML."""
    mime_type = str(getattr(att, "content_type", "") or "").split(";")[0].strip().lower()
    if not mime_type.startswith("image/"):
        return False
    raw_cid = str(getattr(att, "content_id", "") or "").strip().strip("<>").lower()
    disp = str(getattr(att, "content_disposition", "") or "").strip().lower()
    fname = Path(str(getattr(att, "filename", "") or "")).name
    if re.match(
        r"^(?:~WRD\d+\.|image\d{3,}\.(?:png|jpe?g|gif|bmp)$|Outlook-[a-z0-9]+\.(?:png|jpe?g|gif)$|oledata\.mso$|themedata\.thmx$)",
        fname,
        re.IGNORECASE,
    ):
        return True
    if raw_cid and disp != "attachment":
        return True
    if raw_cid and html_body and f"cid:{raw_cid}" in html_body.lower():
        return True
    return False


def persist_msg_attachments(message_id: int, msg, msg_repo: MessageRepository) -> int:
    """Write IMAP message attachments to disk and record metadata in SQLite."""
    atts = [
        a for a in (getattr(msg, "attachments", None) or [])
        if not _is_inline_cid_image(a, getattr(msg, "html", "") or "")
    ]
    if not atts:
        return 0
    dest_dir = get_attachments_dir() / str(message_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    records: list[tuple[str, str, int, str]] = []
    used_names: set[str] = set()
    for idx, att in enumerate(atts, start=1):
        raw_name = Path(getattr(att, "filename", "") or f"attachment_{idx}").name
        safe_name = _SAFE_FILENAME_RE.sub("_", raw_name).strip() or f"attachment_{idx}"
        if safe_name in used_names:
            stem = Path(safe_name).stem
            suf = Path(safe_name).suffix
            safe_name = f"{stem}_{idx}{suf}"
        used_names.add(safe_name)
        payload = getattr(att, "payload", b"") or b""
        if isinstance(payload, str):
            payload = payload.encode("utf-8", errors="replace")
        file_path = dest_dir / safe_name
        file_path.write_bytes(payload)
        mime_type = str(getattr(att, "content_type", "") or "application/octet-stream")
        records.append((safe_name, mime_type, len(payload), str(file_path)))
    msg_repo.save_attachments(message_id, records)
    return len(records)


def _open_imap_mailbox(account: Account):
    if account.imap_security == "NONE":
        return MailBoxUnencrypted(account.imap_host, port=account.imap_port, timeout=20)
    ctx = ssl.create_default_context()
    if account.imap_security == "STARTTLS":
        return MailBoxStartTls(account.imap_host, port=account.imap_port, ssl_context=ctx, timeout=20)
    return MailBox(account.imap_host, port=account.imap_port, ssl_context=ctx, timeout=20)


class ImapSyncWorker(QThread):
    """Syncs IMAP folders incrementally for selected or all configured accounts."""

    sync_progress = Signal(str)  # status message for loader
    sync_finished = Signal(int)  # total new/fetched messages
    new_mail_arrived = Signal(int, str)  # (count, preview_text)
    sync_error = Signal(str)

    INITIAL_NEW_LIMIT = 50
    OLDER_BATCH_SIZE = 200
    AUTO_OLDER_BATCH_SIZE = 50
    FETCH_CHUNK_SIZE = 50

    def __init__(
        self,
        db: Database,
        account_id: int | None = None,
        fetch_older: bool = False,
        resync_existing: bool = False,
        fetch_chunk_size: int | None = None,
        older_batch_size: int | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.account_id = account_id
        self.fetch_older = fetch_older
        self.resync_existing = resync_existing
        self._fetch_chunk_size = fetch_chunk_size or self.FETCH_CHUNK_SIZE
        self._older_batch_size = older_batch_size or self.OLDER_BATCH_SIZE

    def _connect_mailbox(self, account: Account):
        return _open_imap_mailbox(account)

    def _store_message(
        self,
        acc: Account,
        folder: Folder,
        msg,
        msg_repo: MessageRepository,
        notify_if_unread: bool,
        new_inbox_previews: list[str],
    ) -> tuple[int, bool]:
        """Persist one fetched IMAP message and run bounce/reply correlation."""
        uid_int = int(msg.uid) if msg.uid and str(msg.uid).isdigit() else 0
        msg_id_hdr = str((msg.headers.get("message-id") or [""])[0])
        in_reply_to = str((msg.headers.get("in-reply-to") or [""])[0])
        try:
            date_iso = (
                msg.date.astimezone(timezone.utc).isoformat()
                if msg.date
                else ""
            )
        except Exception:
            date_iso = str(msg.date) if msg.date else ""

        is_read = "\\Seen" in msg.flags
        raw_html = resolve_cid_images(msg.html or "", msg)
        clean_html = sanitize_email_html(raw_html)

        bounce_info = parse_bounce_message(
            subject=msg.subject or "",
            sender=msg.from_ or "",
            body_text=msg.text or "",
            raw_rfc822=msg.obj.as_bytes() if msg.obj else None,
        )
        category = classify_email_category(
            sender=msg.from_ or "",
            subject=msg.subject or "",
            body_text=msg.text or "",
            has_list_unsubscribe=bool(msg.headers.get("list-unsubscribe")),
        )

        inserted_id = msg_repo.insert_message(
            account_id=acc.id,  # type: ignore[arg-type]
            folder_id=folder.id,
            uid=uid_int,
            message_id=msg_id_hdr,
            in_reply_to=in_reply_to,
            subject=msg.subject or "(No Subject)",
            sender=msg.from_ or "",
            recipients_to=", ".join(msg.to or []),
            recipients_cc=", ".join(msg.cc or []),
            body_text=msg.text or "",
            body_html=clean_html,
            date_utc=date_iso,
            is_read=is_read,
            is_bounce=bounce_info.is_bounce,
            has_attachments=bool(msg.attachments),
            category=category,
        )

        if inserted_id is not None:
            if msg.attachments:
                persist_msg_attachments(inserted_id, msg, msg_repo)
            if bounce_info.is_bounce:
                msg_repo.apply_bounce_correlation(bounce_info)
            elif in_reply_to:
                msg_repo.apply_reply_correlation(in_reply_to, msg.from_ or "")

            if notify_if_unread and folder.role == "inbox" and not is_read:
                new_inbox_previews.append(
                    f"{msg.from_}: {msg.subject or '(No Subject)'}"
                )
            return uid_int, True

        if self.resync_existing and uid_int > 0:
            updated_id = msg_repo.update_message_body(
                folder_id=folder.id,
                uid=uid_int,
                body_text=msg.text or "",
                body_html=clean_html,
            )
            if updated_id is not None and msg.attachments:
                persist_msg_attachments(updated_id, msg, msg_repo)
            return uid_int, True

        return uid_int, False

    def _fetch_uid_list(
        self,
        mb,
        acc: Account,
        folder: Folder,
        uids: list[int],
        msg_repo: MessageRepository,
        notify_if_unread: bool,
        new_inbox_previews: list[str],
    ) -> int:
        fetched = 0
        # Fetch newest first in safe chunks
        ordered = sorted(uids, reverse=True)
        chunk_size = max(1, self._fetch_chunk_size)
        for i in range(0, len(ordered), chunk_size):
            chunk = ordered[i : i + chunk_size]
            uid_expr = ",".join(str(u) for u in chunk)
            self.sync_progress.emit(
                f"{acc.email}: loading {folder.remote_name} ({min(i + len(chunk), len(ordered))}/{len(ordered)})..."
            )
            for msg in mb.fetch(AND(uid=uid_expr), mark_seen=False):
                _, inserted = self._store_message(
                    acc=acc,
                    folder=folder,
                    msg=msg,
                    msg_repo=msg_repo,
                    notify_if_unread=notify_if_unread,
                    new_inbox_previews=new_inbox_previews,
                )
                if inserted:
                    fetched += 1
            gc.collect()
        return fetched

    def run(self) -> None:
        acc_repo = AccountRepository(self.db)
        msg_repo = MessageRepository(self.db)

        accounts = acc_repo.list_all()
        if self.account_id is not None:
            accounts = [a for a in accounts if a.id == self.account_id]

        total_fetched = 0
        new_inbox_previews: list[str] = []

        for acc in accounts:
            if not acc.imap_host or not acc.id:
                continue
            password = get_account_secret(acc.id)
            if not password:
                self.sync_error.emit(f"{acc.email}: Missing password in Credential Manager.")
                continue

            try:
                self.sync_progress.emit(f"Connecting to {acc.imap_host} ({acc.email})...")
                with self._connect_mailbox(acc) as mb:
                    mb.login(acc.username, password)
                    remote_folders = []
                    for f in mb.folder.list():
                        flags_low = {str(fl).lower() for fl in getattr(f, "flags", ())}
                        if "\\noselect" in flags_low:
                            continue
                        remote_folders.append(f.name)

                    target_folders = [
                        rf for rf in remote_folders
                        if normalize_folder_role(rf) in ("inbox", "sent", "drafts", "spam")
                    ]
                    # Always ensure INBOX is synced first
                    inbox_names = [rf for rf in remote_folders if rf.strip().lower() == "inbox"]
                    for inb in reversed(inbox_names):
                        if inb in target_folders:
                            target_folders.remove(inb)
                        target_folders.insert(0, inb)

                    for rf in target_folders:
                        try:
                            folder = msg_repo.upsert_folder(acc.id, rf)
                            mb.folder.set(rf)

                            # Check UIDVALIDITY so UID resets on server don't block new mails
                            try:
                                status_info = mb.folder.status(rf)
                                raw_uv = status_info.get("UIDVALIDITY")
                                uv = int(raw_uv) if raw_uv is not None and str(raw_uv).isdigit() else None
                            except Exception:
                                uv = None

                            if uv and uv > 0:
                                if folder.uid_validity is not None and folder.uid_validity != uv:
                                    msg_repo.reset_folder_cache(folder.id, uv)
                                    folder.last_uid = 0
                                    folder.uid_validity = uv
                                elif folder.uid_validity is None:
                                    msg_repo.update_folder_uid_validity(folder.id, uv)
                                    folder.uid_validity = uv

                            server_uids = sorted(
                                int(u) for u in mb.uids("ALL") if str(u).isdigit()
                            )
                            if not server_uids:
                                continue

                            cached_uids = msg_repo.get_folder_uids(folder.id)
                            max_server_uid = server_uids[-1]
                            recent_window = set(server_uids[-self.INITIAL_NEW_LIMIT :])

                            # 1. New UIDs (> folder.last_uid) plus any uncached recent UIDs
                            if folder.last_uid == 0:
                                new_uids = [
                                    u for u in server_uids[-self.INITIAL_NEW_LIMIT :]
                                    if u not in cached_uids
                                ]
                            else:
                                new_uids = [
                                    u for u in server_uids
                                    if (u > folder.last_uid or u in recent_window) and u not in cached_uids
                                ]

                            if new_uids:
                                total_fetched += self._fetch_uid_list(
                                    mb,
                                    acc,
                                    folder,
                                    new_uids,
                                    msg_repo,
                                    notify_if_unread=True,
                                    new_inbox_previews=new_inbox_previews,
                                )

                            if max_server_uid > folder.last_uid:
                                msg_repo.update_folder_last_uid(folder.id, max_server_uid)

                            # 2. Older missing UIDs (larger batch on manual Sync Now, progressive backfill on auto-sync)
                            if folder.role in ("inbox", "sent"):
                                refreshed_cached = cached_uids | set(new_uids)
                                missing_older = [
                                    u for u in server_uids
                                    if u not in refreshed_cached
                                ]
                                if missing_older:
                                    batch_size = self._older_batch_size if self.fetch_older else self.AUTO_OLDER_BATCH_SIZE
                                    older_batch = missing_older[-batch_size:]
                                    total_fetched += self._fetch_uid_list(
                                        mb,
                                        acc,
                                        folder,
                                        older_batch,
                                        msg_repo,
                                        notify_if_unread=False,
                                        new_inbox_previews=new_inbox_previews,
                                    )
                            # 3. Re-sync existing cached messages if requested (e.g. to restore HTML/CSS)
                            if self.resync_existing and cached_uids and folder.role in ("inbox", "sent", "spam"):
                                already_fetched = set(new_uids)
                                to_refresh = sorted(u for u in cached_uids if u in set(server_uids) and u not in already_fetched)
                                if to_refresh:
                                    refresh_batch = to_refresh[-self._older_batch_size:]
                                    total_fetched += self._fetch_uid_list(
                                        mb,
                                        acc,
                                        folder,
                                        refresh_batch,
                                        msg_repo,
                                        notify_if_unread=False,
                                        new_inbox_previews=new_inbox_previews,
                                    )
                        except Exception as folder_exc:
                            self.sync_error.emit(f"{acc.email} ({rf}): {folder_exc}")
            except Exception as exc:
                self.sync_error.emit(f"{acc.email}: {exc}")

        if new_inbox_previews:
            if len(new_inbox_previews) <= 3:
                preview = "\n".join(new_inbox_previews)
            else:
                preview = (
                    f"{new_inbox_previews[0]}\n"
                    f"and {len(new_inbox_previews) - 1} more new messages."
                )
            self.new_mail_arrived.emit(len(new_inbox_previews), preview)

        self.sync_finished.emit(total_fetched)


class AttachmentFetchWorker(QThread):
    """On-demand downloader for attachments of an already-cached IMAP message."""

    fetched = Signal(int)  # message_id
    failed = Signal(str)

    def __init__(self, db: Database, message_id: int, parent=None) -> None:
        super().__init__(parent)
        self.db = db
        self.message_id = message_id

    def run(self) -> None:
        acc_repo = AccountRepository(self.db)
        msg_repo = MessageRepository(self.db)
        msg_row = msg_repo.get_message(self.message_id)
        if not msg_row or not msg_row.uid:
            self.fetched.emit(self.message_id)
            return
        acc = acc_repo.get_by_id(msg_row.account_id)
        folder = msg_repo.get_folder_by_id(msg_row.folder_id)
        if not acc or not folder or not acc.imap_host:
            self.fetched.emit(self.message_id)
            return
        password = get_account_secret(acc.id) if acc.id else None
        if not password:
            self.failed.emit("Missing password in Credential Manager.")
            return
        try:
            with _open_imap_mailbox(acc) as mb:
                mb.login(acc.username, password)
                mb.folder.set(folder.remote_name)
                for msg in mb.fetch(AND(uid=str(msg_row.uid)), mark_seen=False):
                    persist_msg_attachments(self.message_id, msg, msg_repo)
                    if msg.html and "cid:" in (msg_row.body_html or "").lower():
                        resolved_html = sanitize_email_html(resolve_cid_images(msg.html, msg))
                        msg_repo.update_message_body(
                            folder_id=msg_row.folder_id,
                            uid=msg_row.uid,
                            body_text=msg.text or msg_row.body_text,
                            body_html=resolved_html,
                        )
                    break
            self.fetched.emit(self.message_id)
        except Exception as exc:
            self.failed.emit(str(exc))

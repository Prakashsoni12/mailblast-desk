"""Single-message Compose / Reply / Forward dialog."""

from __future__ import annotations

import base64
import html as html_lib
import mimetypes
import re
import smtplib
import ssl
import uuid
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from PySide6.QtCore import QStringListModel, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from mailblast.config.settings import AppSettings
from mailblast.core.ai_assistant import (
    AI_TONE_OPTIONS,
    AiAssistantError,
    AiComposeResult,
    refine_email,
    split_quoted_reply,
)
from mailblast.core.security import get_account_secret
from mailblast.core.templating import html_to_plain_text
from mailblast.db.repositories.account_repo import Account, AccountRepository
from mailblast.db.repositories.message_repo import MessageRepository
from mailblast.ui.views.signature_dialog import SignatureDialog
from mailblast.ui.widgets.spellcheck_text_edit import SpellcheckTextEdit

_DATA_URI_RE = re.compile(
    r"data:(image/[a-zA-Z0-9.+\-]+);base64,([A-Za-z0-9+/=\s]+)",
    re.IGNORECASE,
)


class _SingleSendThread(QThread):
    finished_send = Signal(bool, str)

    def __init__(
        self,
        account: Account,
        to_addr: str,
        subject: str,
        body_text: str,
        in_reply_to: str,
        attachment_paths: list[str],
        signature_html: str = "",
        msg_repo: MessageRepository | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.account = account
        self.to_addr = to_addr
        self.subject = subject
        self.body_text = body_text
        self.in_reply_to = in_reply_to
        self.attachment_paths = attachment_paths
        self.signature_html = signature_html
        self.msg_repo = msg_repo

    def run(self) -> None:
        try:
            password = get_account_secret(self.account.id) if self.account.id else None
            if not password:
                self.finished_send.emit(False, "Password not found in Credential Manager.")
                return

            sender_domain = (
                self.account.email.split("@")[-1] if "@" in self.account.email else "localhost"
            )
            msg_id = make_msgid(idstring=uuid.uuid4().hex[:12], domain=sender_domain)

            msg = EmailMessage()
            msg["From"] = formataddr((self.account.display_name, self.account.email))
            msg["To"] = self.to_addr
            msg["Subject"] = self.subject
            msg["Date"] = formatdate(localtime=True)
            msg["Message-ID"] = msg_id
            if self.in_reply_to:
                msg["In-Reply-To"] = self.in_reply_to
                msg["References"] = self.in_reply_to

            body_html_saved = ""
            if self.signature_html:
                sig_plain = html_to_plain_text(self.signature_html)
                full_plain = f"{self.body_text}\n\n{sig_plain}".strip() if sig_plain else self.body_text
                msg.set_content(full_plain)

                escaped_body = html_lib.escape(self.body_text).replace("\n", "<br>")
                raw_html = (
                    f"<div style='font-family:Segoe UI,Arial,sans-serif;font-size:14px;'>"
                    f"{escaped_body}</div>{self.signature_html}"
                )
                body_html_saved = raw_html
                # Convert inline data:image/...;base64,... logos to RFC 2387 CID parts
                cid_parts: list[tuple[str, str, bytes]] = []

                def _to_cid(match: re.Match[str]) -> str:
                    mime_str = match.group(1).lower()
                    b64_data = re.sub(r"\s+", "", match.group(2))
                    raw_bytes = base64.b64decode(b64_data)
                    cid = f"sigimg_{uuid.uuid4().hex[:10]}@{sender_domain}"
                    cid_parts.append((cid, mime_str, raw_bytes))
                    return f"cid:{cid}"

                cid_html = _DATA_URI_RE.sub(_to_cid, raw_html)
                msg.add_alternative(cid_html, subtype="html")
                html_part = msg.get_body(preferencelist=("html",))
                if html_part is not None:
                    for cid, mime_str, raw_bytes in cid_parts:
                        maintype, subtype = mime_str.split("/", 1)
                        html_part.add_related(
                            raw_bytes,
                            maintype=maintype,
                            subtype=subtype,
                            cid=f"<{cid}>",
                        )
            else:
                msg.set_content(self.body_text)

            attached_any = False
            for att_str in self.attachment_paths:
                p = Path(att_str)
                if p.is_file():
                    ctype, _ = mimetypes.guess_type(str(p))
                    maintype, subtype = (
                        ctype.split("/", 1) if ctype else ("application", "octet-stream")
                    )
                    msg.add_attachment(
                        p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name
                    )
                    attached_any = True

            ctx = ssl.create_default_context()
            if self.account.smtp_security == "SSL":
                with smtplib.SMTP_SSL(
                    self.account.smtp_host, self.account.smtp_port, timeout=20, context=ctx
                ) as server:
                    server.ehlo()
                    server.login(self.account.username, password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(
                    self.account.smtp_host, self.account.smtp_port, timeout=20
                ) as server:
                    server.ehlo()
                    if self.account.smtp_security == "STARTTLS":
                        server.starttls(context=ctx)
                        server.ehlo()
                    server.login(self.account.username, password)
                    server.send_message(msg)

            if self.msg_repo and self.account.id is not None:
                self.msg_repo.record_local_sent_message(
                    account_id=self.account.id,
                    message_id=msg_id,
                    in_reply_to=self.in_reply_to,
                    subject=self.subject,
                    sender=str(msg["From"]),
                    recipients_to=self.to_addr,
                    body_text=self.body_text,
                    body_html=body_html_saved,
                    has_attachments=attached_any,
                )
            self.finished_send.emit(True, "Message sent.")
        except Exception as exc:
            self.finished_send.emit(False, str(exc))


class _AiComposeThread(QThread):
    finished_ai = Signal(bool, object)

    def __init__(
        self,
        subject: str,
        draft_body: str,
        tone: str,
        sender_name: str,
        recipient_hint: str,
        settings: AppSettings,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.subject = subject
        self.draft_body = draft_body
        self.tone = tone
        self.sender_name = sender_name
        self.recipient_hint = recipient_hint
        self.settings = settings

    def run(self) -> None:
        try:
            res = refine_email(
                subject=self.subject,
                draft_body=self.draft_body,
                tone=self.tone,
                sender_name=self.sender_name,
                recipient_hint=self.recipient_hint,
                settings=self.settings,
            )
            self.finished_ai.emit(True, res)
        except AiAssistantError as exc:
            self.finished_ai.emit(False, str(exc))
        except Exception as exc:
            self.finished_ai.emit(False, f"AI Compose error: {exc}")


class ComposeDialog(QDialog):
    """Compose a new email, reply, or forward."""

    def __init__(
        self,
        account_repo: AccountRepository,
        to_addr: str = "",
        subject: str = "",
        quoted_body: str = "",
        in_reply_to: str = "",
        default_account_id: int | None = None,
        msg_repo: MessageRepository | None = None,
        draft_id: int | None = None,
        body_text: str | None = None,
        settings: AppSettings | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.account_repo = account_repo
        self.msg_repo = msg_repo or MessageRepository(account_repo.db)
        self._settings = settings or AppSettings.load()
        self.in_reply_to = in_reply_to
        self._draft_id: int | None = draft_id
        self._attachments: list[str] = []
        self._send_thread: _SingleSendThread | None = None
        self._ai_thread: _AiComposeThread | None = None
        self._pending_ai_result: AiComposeResult | None = None
        self._pending_quoted_suffix: str = ""
        self._spell_span: tuple[str, str, int, int] = ("", "", -1, -1)
        self._dirty = False

        self.setWindowTitle("Compose Email")
        self.resize(720, 580)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.from_combo = QComboBox()
        for acc in self.account_repo.list_all():
            self.from_combo.addItem(f"{acc.label} <{acc.email}>", acc.id)
        if default_account_id is not None:
            idx = self.from_combo.findData(default_account_id)
            if idx >= 0:
                self.from_combo.setCurrentIndex(idx)
        form.addRow("From:", self.from_combo)

        self.to_edit = QLineEdit(to_addr)
        self.to_edit.setPlaceholderText("Start typing name or email...")
        self._setup_to_autocomplete()
        form.addRow("To:", self.to_edit)

        self.subject_edit = QLineEdit(subject)
        form.addRow("Subject:", self.subject_edit)

        att_row = QHBoxLayout()
        att_btn = QPushButton("Attach File(s)")
        att_btn.clicked.connect(self._pick_attachments)
        self.att_lbl = QLabel("None")
        att_row.addWidget(att_btn)
        att_row.addWidget(self.att_lbl, 1)
        form.addRow("Attachments:", att_row)

        layout.addLayout(form)

        # --- AI Compose Toolbar ---
        ai_row = QHBoxLayout()
        ai_row.addWidget(QLabel("AI Tone:"))
        self.ai_tone_combo = QComboBox()
        for t_key, t_label in AI_TONE_OPTIONS:
            self.ai_tone_combo.addItem(t_label, t_key)
        t_idx = self.ai_tone_combo.findData(self._settings.ai_default_tone)
        if t_idx >= 0:
            self.ai_tone_combo.setCurrentIndex(t_idx)
        ai_row.addWidget(self.ai_tone_combo)

        self.ai_compose_btn = QPushButton("Compose Mail with AI")
        self.ai_compose_btn.clicked.connect(self._run_ai_compose)
        self.ai_compose_btn.setVisible(self._settings.ai_enabled)
        self.ai_tone_combo.setVisible(self._settings.ai_enabled)
        ai_row.addWidget(self.ai_compose_btn)

        self.ai_status_lbl = QLabel("")
        ai_row.addWidget(self.ai_status_lbl, 1)
        layout.addLayout(ai_row)

        self.body_edit = SpellcheckTextEdit(
            spellcheck_enabled=self._settings.spellcheck_enabled,
            parent=self,
        )
        self.body_edit.spelling_suggestion_available.connect(self._on_spelling_suggestion)
        if body_text is not None:
            self.body_edit.setPlainText(body_text)
        elif quoted_body:
            self.body_edit.setPlainText(f"\n\n{quoted_body}")
        self._initial_body = self.body_edit.toPlainText()
        layout.addWidget(self.body_edit, 1)

        # --- Inline Automatic Misspelling Suggestion Bar ---
        self.spell_bar = QWidget()
        spell_layout = QHBoxLayout(self.spell_bar)
        spell_layout.setContentsMargins(4, 2, 4, 2)
        self.spell_lbl = QLabel("")
        self.spell_fix_btn = QPushButton("Fix")
        self.spell_fix_btn.clicked.connect(self._apply_spell_suggestion)
        self.spell_ignore_btn = QPushButton("Ignore")
        self.spell_ignore_btn.clicked.connect(self._ignore_spell_suggestion)
        spell_layout.addWidget(self.spell_lbl)
        spell_layout.addWidget(self.spell_fix_btn)
        spell_layout.addWidget(self.spell_ignore_btn)
        spell_layout.addStretch()
        self.spell_bar.hide()
        layout.addWidget(self.spell_bar)

        # --- AI Review / Apply Bar ---
        self.ai_review_bar = QFrame()
        self.ai_review_bar.setFrameShape(QFrame.Shape.StyledPanel)
        review_layout = QVBoxLayout(self.ai_review_bar)
        review_layout.setContentsMargins(8, 8, 8, 8)
        self.ai_review_header = QLabel("AI Refined Draft Preview:")
        review_layout.addWidget(self.ai_review_header)
        self.ai_preview_edit = QTextEdit()
        self.ai_preview_edit.setReadOnly(True)
        self.ai_preview_edit.setMaximumHeight(140)
        review_layout.addWidget(self.ai_preview_edit)
        review_btns = QHBoxLayout()
        self.ai_apply_btn = QPushButton("Apply to Mail")
        self.ai_apply_btn.setObjectName("PrimaryButton")
        self.ai_apply_btn.clicked.connect(self._apply_ai_result)
        self.ai_regen_btn = QPushButton("Regenerate")
        self.ai_regen_btn.clicked.connect(self._run_ai_compose)
        self.ai_discard_btn = QPushButton("Discard")
        self.ai_discard_btn.clicked.connect(self._discard_ai_result)
        review_btns.addStretch()
        review_btns.addWidget(self.ai_discard_btn)
        review_btns.addWidget(self.ai_regen_btn)
        review_btns.addWidget(self.ai_apply_btn)
        review_layout.addLayout(review_btns)
        self.ai_review_bar.hide()
        layout.addWidget(self.ai_review_bar)

        btn_row = QHBoxLayout()
        self.draft_status_lbl = QLabel("")
        self.include_sig_check = QCheckBox("Include Signature")
        self.edit_sig_btn = QPushButton("Edit Signature")
        self.edit_sig_btn.clicked.connect(self._open_signature_designer)
        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("PrimaryButton")
        self.send_btn.clicked.connect(self._send)
        cancel_btn = QPushButton("Close")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.include_sig_check)
        btn_row.addWidget(self.edit_sig_btn)
        btn_row.addWidget(self.draft_status_lbl)
        btn_row.addStretch()
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.send_btn)
        layout.addLayout(btn_row)
        self._sync_signature_checkbox()

        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(1200)
        self._draft_timer.timeout.connect(self._save_draft)

        self.to_edit.textChanged.connect(self._on_content_changed)
        self.subject_edit.textChanged.connect(self._on_content_changed)
        self.body_edit.textChanged.connect(self._on_content_changed)
        self.from_combo.currentIndexChanged.connect(self._on_content_changed)

    def _setup_to_autocomplete(self) -> None:
        suggestions = self.msg_repo.list_known_emails()
        self._to_completer_model = QStringListModel(suggestions, self)
        self._to_completer = QCompleter(self._to_completer_model, self)
        self._to_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._to_completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._to_completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._to_completer.setWidget(self.to_edit)
        self.to_edit.textEdited.connect(self._on_to_text_edited)
        self._to_completer.activated.connect(self._on_to_suggestion_activated)

    def _on_to_text_edited(self, text: str) -> None:
        token = text.rsplit(",", 1)[-1].strip()
        if not token:
            self._to_completer.popup().hide()
            return
        self._to_completer.setCompletionPrefix(token)
        if self._to_completer.completionCount() > 0:
            self._to_completer.complete()
        else:
            self._to_completer.popup().hide()

    def _on_to_suggestion_activated(self, chosen: str) -> None:
        current = self.to_edit.text()
        if "," in current:
            prefix = current.rsplit(",", 1)[0].rstrip()
            new_text = f"{prefix}, {chosen}" if prefix else chosen
        else:
            new_text = chosen
        self.to_edit.setText(new_text)
        self.to_edit.setCursorPosition(len(new_text))

    def _sync_signature_checkbox(self) -> None:
        acc_id = self.from_combo.currentData()
        has_sig = False
        if acc_id is not None:
            acc = self.account_repo.get_by_id(int(acc_id))
            has_sig = bool(acc and acc.signature_html.strip())
        self.include_sig_check.setChecked(has_sig)
        self.include_sig_check.setEnabled(has_sig)

    def _open_signature_designer(self) -> None:
        acc_id = self.from_combo.currentData()
        if acc_id is None:
            QMessageBox.warning(self, "No Account", "Configure a mail account first.")
            return
        acc = self.account_repo.get_by_id(int(acc_id))
        if not acc:
            return
        dlg = SignatureDialog(acc.signature_html, parent=self)
        if dlg.exec() == SignatureDialog.DialogCode.Accepted:
            self.account_repo.update_signature(acc.id, dlg.signature_html())  # type: ignore[arg-type]
            self._sync_signature_checkbox()

    def _on_content_changed(self) -> None:
        self._dirty = True
        self._sync_signature_checkbox()
        self._draft_timer.start()

    def _has_draft_content(self) -> bool:
        to_val = self.to_edit.text().strip()
        subj_val = self.subject_edit.text().strip()
        body_val = self.body_edit.toPlainText()
        body_changed = body_val.strip() != "" and body_val != self._initial_body
        return bool(to_val or subj_val or body_changed or self._draft_id is not None)

    def _save_draft(self) -> None:
        acc_id = self.from_combo.currentData()
        if acc_id is None or not self._has_draft_content():
            return
        account = self.account_repo.get_by_id(int(acc_id))
        sender_str = f"{account.display_name} <{account.email}>" if account else ""
        self._draft_id = self.msg_repo.save_local_draft(
            account_id=int(acc_id),
            draft_id=self._draft_id,
            to_addr=self.to_edit.text().strip(),
            subject=self.subject_edit.text().strip(),
            body_text=self.body_edit.toPlainText(),
            in_reply_to=self.in_reply_to,
            sender=sender_str,
        )
        self._dirty = False
        self.draft_status_lbl.setText("Draft saved automatically")

    def reject(self) -> None:
        if self._draft_timer.isActive():
            self._draft_timer.stop()
        if self._dirty:
            self._save_draft()
        super().reject()

    def _pick_attachments(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Select Attachment(s)")
        if paths:
            self._attachments.extend(paths)
            self.att_lbl.setText(f"{len(self._attachments)} file(s)")

    def _send(self) -> None:
        acc_id = self.from_combo.currentData()
        if acc_id is None:
            QMessageBox.warning(self, "No Account", "Configure a mail account first.")
            return
        account = self.account_repo.get_by_id(int(acc_id))
        if not account:
            return

        to_addr = self.to_edit.text().strip()
        if not to_addr:
            QMessageBox.warning(self, "Missing Recipient", "Enter a 'To' email address.")
            return

        self.send_btn.setEnabled(False)
        self.send_btn.setText("Sending...")
        sig_html = account.signature_html if self.include_sig_check.isChecked() else ""
        self._send_thread = _SingleSendThread(
            account=account,
            to_addr=to_addr,
            subject=self.subject_edit.text().strip(),
            body_text=self.body_edit.toPlainText(),
            in_reply_to=self.in_reply_to,
            attachment_paths=list(self._attachments),
            signature_html=sig_html,
            msg_repo=self.msg_repo,
            parent=self,
        )
        self._send_thread.finished_send.connect(self._on_finished)
        self._send_thread.start()

    def _on_spelling_suggestion(self, word: str, suggestion: str, start: int, end: int) -> None:
        self._spell_span = (word, suggestion, start, end)
        if word and suggestion and start >= 0:
            self.spell_lbl.setText(f"Spelling suggestion: '{word}' -> '{suggestion}'")
            self.spell_fix_btn.setText(f"Use '{suggestion}'")
            self.spell_bar.show()
        else:
            self.spell_bar.hide()

    def _apply_spell_suggestion(self) -> None:
        _word, suggestion, start, end = self._spell_span
        if suggestion and start >= 0 and end > start:
            self.body_edit.replace_span(start, end, suggestion)
            self.spell_bar.hide()

    def _ignore_spell_suggestion(self) -> None:
        word, _suggestion, _start, _end = self._spell_span
        if word:
            self.body_edit._ignore_word(word)
            self.spell_bar.hide()

    def _run_ai_compose(self) -> None:
        if not self._settings.ai_enabled:
            QMessageBox.information(self, "AI Compose", "AI Compose is disabled in Settings.")
            return
        full_body = self.body_edit.toPlainText()
        user_draft, quoted_suffix = split_quoted_reply(full_body)
        subject = self.subject_edit.text().strip()
        if not user_draft.strip() and not subject:
            QMessageBox.information(
                self,
                "Compose Mail with AI",
                "Write a rough draft or enter a Subject first so AI can refine it.",
            )
            return

        sender_name = ""
        acc_id = self.from_combo.currentData()
        if acc_id is not None:
            acc = self.account_repo.get_by_id(int(acc_id))
            if acc:
                sender_name = acc.display_name or acc.label

        self._pending_quoted_suffix = quoted_suffix
        self.ai_compose_btn.setEnabled(False)
        self.ai_compose_btn.setText("Refining...")
        self.ai_regen_btn.setEnabled(False)
        self.ai_status_lbl.setText("Detecting intent, fixing spelling & polishing tone...")

        self._ai_thread = _AiComposeThread(
            subject=subject,
            draft_body=user_draft,
            tone=str(self.ai_tone_combo.currentData() or "professional"),
            sender_name=sender_name,
            recipient_hint=self.to_edit.text().strip(),
            settings=self._settings,
            parent=self,
        )
        self._ai_thread.finished_ai.connect(self._on_ai_finished)
        self._ai_thread.start()

    def _on_ai_finished(self, ok: bool, payload: object) -> None:
        self.ai_compose_btn.setEnabled(True)
        self.ai_compose_btn.setText("Compose Mail with AI")
        self.ai_regen_btn.setEnabled(True)
        if not ok:
            self.ai_status_lbl.setText("")
            QMessageBox.warning(self, "Compose Mail with AI", str(payload))
            return

        res: AiComposeResult = payload  # type: ignore[assignment]
        self._pending_ai_result = res
        note_suffix = f" ({res.notes})" if res.notes else ""
        self.ai_review_header.setText(f"AI Refined Draft Preview{note_suffix}:")
        preview_text = (
            f"Subject: {res.subject}\n\n{res.body}"
            if res.subject and res.subject != self.subject_edit.text().strip()
            else res.body
        )
        self.ai_preview_edit.setPlainText(preview_text)
        self.ai_status_lbl.setText("Preview ready — review and click Apply to Mail.")
        self.ai_review_bar.show()

    def _apply_ai_result(self) -> None:
        if self._pending_ai_result is None:
            return
        res = self._pending_ai_result
        if res.subject and (
            not self.subject_edit.text().strip()
            or res.subject.lower() != self.subject_edit.text().strip().lower()
        ):
            self.subject_edit.setText(res.subject)

        new_full_body = res.body + self._pending_quoted_suffix
        cursor = self.body_edit.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(new_full_body)
        cursor.endEditBlock()
        self.body_edit.setTextCursor(cursor)

        self.ai_review_bar.hide()
        self.ai_status_lbl.setText("Applied AI refinement (Ctrl+Z to undo).")
        self._pending_ai_result = None

    def _discard_ai_result(self) -> None:
        self._pending_ai_result = None
        self.ai_review_bar.hide()
        self.ai_status_lbl.setText("")

    def _on_finished(self, ok: bool, detail: str) -> None:
        self.send_btn.setEnabled(True)
        self.send_btn.setText("Send")
        if ok:
            if self._draft_timer.isActive():
                self._draft_timer.stop()
            if self._draft_id is not None:
                self.msg_repo.delete_local_draft(self._draft_id)
                self._draft_id = None
            QMessageBox.information(self, "Sent", detail)
            self.accept()
        else:
            QMessageBox.critical(self, "Send Failed", detail)

"""QTextEdit subclass with automatic misspelling underline and correction suggestions."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QTextEdit

from mailblast.core.spellcheck import SpellCheckService, get_spellcheck_service


class SpellcheckHighlighter(QSyntaxHighlighter):
    """Highlights misspelled words with a red wavy underline, skipping quoted reply blocks."""

    def __init__(
        self,
        document: QTextDocument,
        service: SpellCheckService | None,
        enabled: bool = True,
    ) -> None:
        super().__init__(document)
        self._service = service
        self._enabled = enabled
        self._fmt = QTextCharFormat()
        self._fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SpellCheckUnderline)
        self._fmt.setUnderlineColor(QColor("#D93025"))

    def set_service(self, service: SpellCheckService | None) -> None:
        self._service = service

    def set_enabled(self, enabled: bool) -> None:
        if self._enabled != enabled:
            self._enabled = enabled
            self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        # State 1 = inside trailing quoted reply/forward block
        prev_state = self.previousBlockState()
        if prev_state == 1 or (self._service is not None and self._service.is_quoted_reply_marker(text)):
            self.setCurrentBlockState(1)
            return
        self.setCurrentBlockState(0)

        if not self._enabled or not text or self._service is None:
            return

        for start, end, _word in self._service.find_misspellings(text):
            self.setFormat(start, end - start, self._fmt)


class SpellcheckTextEdit(QTextEdit):
    """Rich-text/plain-text editor with live misspelling underlines and suggestion signals."""

    spelling_suggestion_available = Signal(str, str, int, int)

    def __init__(
        self,
        parent=None,
        service: SpellCheckService | None = None,
        spellcheck_enabled: bool = True,
    ) -> None:
        super().__init__(parent)
        self._spellcheck_enabled = spellcheck_enabled
        self._service: SpellCheckService | None = (
            service if service is not None else (get_spellcheck_service() if spellcheck_enabled else None)
        )
        self._highlighter = SpellcheckHighlighter(
            self.document(), self._service, enabled=spellcheck_enabled
        )

        self._suggest_timer = QTimer(self)
        self._suggest_timer.setSingleShot(True)
        self._suggest_timer.setInterval(300)
        self._suggest_timer.timeout.connect(self._emit_cursor_suggestion)

        self.textChanged.connect(self._schedule_suggestion_check)
        self.cursorPositionChanged.connect(self._schedule_suggestion_check)

    def _ensure_service(self) -> SpellCheckService:
        if self._service is None:
            self._service = get_spellcheck_service()
            self._highlighter.set_service(self._service)
        return self._service

    def set_spellcheck_enabled(self, enabled: bool) -> None:
        self._spellcheck_enabled = enabled
        if enabled:
            self._ensure_service()
        self._highlighter.set_enabled(enabled)
        if not enabled:
            self.spelling_suggestion_available.emit("", "", -1, -1)

    def _schedule_suggestion_check(self) -> None:
        if self._spellcheck_enabled:
            self._suggest_timer.start()

    def _word_span_at_cursor(self, cursor: QTextCursor) -> tuple[str, int, int]:
        """Return (word, doc_start, doc_end) around or immediately left of the cursor."""
        block = cursor.block()
        block_text = block.text()
        block_pos = block.position()
        rel_pos = cursor.position() - block_pos

        # If cursor is right after a space/punctuation, inspect the word just before it
        probe = rel_pos
        if probe > 0 and (probe == len(block_text) or not block_text[probe].isalpha()):
            if block_text[probe - 1].isalpha():
                probe -= 1

        service = self._ensure_service()
        for start, end, word in service.find_misspellings(block_text):
            if start <= probe <= end:
                return word, block_pos + start, block_pos + end
        return "", -1, -1

    def _emit_cursor_suggestion(self) -> None:
        if not self._spellcheck_enabled:
            self.spelling_suggestion_available.emit("", "", -1, -1)
            return
        word, start, end = self._word_span_at_cursor(self.textCursor())
        if not word:
            self.spelling_suggestion_available.emit("", "", -1, -1)
            return
        opts = self._ensure_service().suggestions(word, limit=1)
        if opts:
            self.spelling_suggestion_available.emit(word, opts[0], start, end)
        else:
            self.spelling_suggestion_available.emit("", "", -1, -1)

    def replace_span(self, start: int, end: int, replacement: str) -> None:
        """Replace a character range in a single undoable edit block."""
        if start < 0 or end <= start:
            return
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(replacement)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = self.createStandardContextMenu()
        if self._spellcheck_enabled:
            click_cursor = self.cursorForPosition(event.pos())
            word, start, end = self._word_span_at_cursor(click_cursor)
            if word:
                suggestions = self._ensure_service().suggestions(word, limit=5)
                first_action = menu.actions()[0] if menu.actions() else None
                if suggestions:
                    for sug in suggestions:
                        act = menu.addAction(f"Replace with '{sug}'")
                        act.triggered.connect(
                            lambda _checked=False, s=start, e=end, r=sug: self.replace_span(s, e, r)
                        )
                        if first_action:
                            menu.removeAction(act)
                            menu.insertAction(first_action, act)
                else:
                    no_sug = menu.addAction("(No spelling suggestions)")
                    no_sug.setEnabled(False)
                    if first_action:
                        menu.removeAction(no_sug)
                        menu.insertAction(first_action, no_sug)

                add_act = menu.addAction(f"Add '{word}' to Dictionary")
                add_act.triggered.connect(lambda _checked=False, w=word: self._add_word(w))
                ign_act = menu.addAction(f"Ignore '{word}'")
                ign_act.triggered.connect(lambda _checked=False, w=word: self._ignore_word(w))
                if first_action:
                    menu.removeAction(add_act)
                    menu.insertAction(first_action, add_act)
                    menu.removeAction(ign_act)
                    menu.insertAction(first_action, ign_act)
                    menu.insertSeparator(first_action)
        menu.exec(event.globalPos())

    def _add_word(self, word: str) -> None:
        self._ensure_service().add_to_dictionary(word)
        self._highlighter.rehighlight()
        self._emit_cursor_suggestion()

    def _ignore_word(self, word: str) -> None:
        self._ensure_service().ignore_word(word)
        self._highlighter.rehighlight()
        self._emit_cursor_suggestion()

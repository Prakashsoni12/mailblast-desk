"""Reusable Find & Replace bar supporting QTextEdit, QWebEngineView, and QTableWidget."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
    QTextEdit,
)


class FindReplaceBar(QWidget):
    """Collapsible Find (and optional Replace) bar for editors, web previews, and tables."""

    def __init__(
        self,
        target: QTextEdit | QWebEngineView | list[QTableWidget],
        allow_replace: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._target = target
        self._allow_replace = allow_replace
        self._table_match_idx = -1

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 4)
        root.setSpacing(4)

        # Find row
        find_row = QHBoxLayout()
        find_row.setSpacing(6)
        find_row.addWidget(QLabel("Find:"))
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Search text...")
        self.find_edit.returnPressed.connect(self.find_next)
        self.find_edit.textChanged.connect(self._on_find_text_changed)

        self.case_check = QCheckBox("Match Case")
        self.prev_btn = QPushButton("Prev")
        self.prev_btn.clicked.connect(self.find_prev)
        self.next_btn = QPushButton("Next")
        self.next_btn.clicked.connect(self.find_next)
        self.status_lbl = QLabel("")
        close_btn = QPushButton("✕")
        close_btn.setFixedWidth(28)
        close_btn.clicked.connect(self.close_bar)

        find_row.addWidget(self.find_edit, 1)
        find_row.addWidget(self.case_check)
        find_row.addWidget(self.prev_btn)
        find_row.addWidget(self.next_btn)
        find_row.addWidget(self.status_lbl)
        find_row.addWidget(close_btn)
        root.addLayout(find_row)

        # Replace row (for QTextEdit code/body boxes)
        self.replace_row_widget = QWidget()
        rep_row = QHBoxLayout(self.replace_row_widget)
        rep_row.setContentsMargins(0, 0, 0, 0)
        rep_row.setSpacing(6)
        rep_row.addWidget(QLabel("Replace:"))
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("Replace with...")
        self.replace_btn = QPushButton("Replace")
        self.replace_btn.clicked.connect(self.replace_one)
        self.replace_all_btn = QPushButton("Replace All")
        self.replace_all_btn.clicked.connect(self.replace_all)

        rep_row.addWidget(self.replace_edit, 1)
        rep_row.addWidget(self.replace_btn)
        rep_row.addWidget(self.replace_all_btn)
        root.addWidget(self.replace_row_widget)
        self.replace_row_widget.setVisible(allow_replace)

        self.hide()

    def open_find(self, show_replace: bool = False) -> None:
        self.replace_row_widget.setVisible(self._allow_replace and show_replace)
        self.show()
        self.find_edit.setFocus()
        self.find_edit.selectAll()

    def close_bar(self) -> None:
        if isinstance(self._target, QWebEngineView):
            self._target.findText("")
        self.hide()

    def _on_find_text_changed(self) -> None:
        self._table_match_idx = -1
        if not self.find_edit.text():
            self.status_lbl.setText("")
            if isinstance(self._target, QWebEngineView):
                self._target.findText("")

    def _text_find_flags(self, backward: bool = False) -> QTextDocument.FindFlag:
        flags = QTextDocument.FindFlag(0)
        if backward:
            flags |= QTextDocument.FindFlag.FindBackward
        if self.case_check.isChecked():
            flags |= QTextDocument.FindFlag.FindCaseSensitively
        return flags

    def _count_text_matches(self, editor: QTextEdit, query: str) -> int:
        if not query:
            return 0
        text = editor.toPlainText()
        if not self.case_check.isChecked():
            return text.lower().count(query.lower())
        return text.count(query)

    def find_next(self) -> bool:
        return self._find(backward=False)

    def find_prev(self) -> bool:
        return self._find(backward=True)

    def _find(self, backward: bool = False) -> bool:
        query = self.find_edit.text()
        if not query:
            self.status_lbl.setText("")
            return False

        if isinstance(self._target, QTextEdit):
            flags = self._text_find_flags(backward=backward)
            found = self._target.find(query, flags)
            if not found:
                # Wrap around
                cursor = self._target.textCursor()
                cursor.movePosition(
                    QTextCursor.MoveOperation.End if backward else QTextCursor.MoveOperation.Start
                )
                self._target.setTextCursor(cursor)
                found = self._target.find(query, flags)
            total = self._count_text_matches(self._target, query)
            self.status_lbl.setText(f"{total} match(es)" if found else "Not found")
            return found

        if isinstance(self._target, QWebEngineView):
            flags = QWebEnginePage.FindFlag(0)
            if backward:
                flags |= QWebEnginePage.FindFlag.FindBackward
            if self.case_check.isChecked():
                flags |= QWebEnginePage.FindFlag.FindCaseSensitively
            self._target.findText(
                query,
                flags,
                lambda ok: self.status_lbl.setText("Found" if ok else "Not found"),
            )
            return True

        if isinstance(self._target, list):
            return self._find_in_tables(query, backward=backward)

        return False

    def _find_in_tables(self, query: str, backward: bool = False) -> bool:
        matches: list[tuple[QTableWidget, int, int]] = []
        case_sens = self.case_check.isChecked()
        needle = query if case_sens else query.lower()
        for tbl in self._target:
            for r in range(tbl.rowCount()):
                for c in range(tbl.columnCount()):
                    item = tbl.item(r, c)
                    if not item:
                        continue
                    hay = item.text() if case_sens else item.text().lower()
                    if needle in hay:
                        matches.append((tbl, r, c))
        if not matches:
            self.status_lbl.setText("Not found")
            return False
        if backward:
            self._table_match_idx = (self._table_match_idx - 1) % len(matches)
        else:
            self._table_match_idx = (self._table_match_idx + 1) % len(matches)
        tbl, row, col = matches[self._table_match_idx]
        tbl.setCurrentCell(row, col)
        tbl.scrollToItem(tbl.item(row, col))
        self.status_lbl.setText(f"{self._table_match_idx + 1}/{len(matches)}")
        return True

    def replace_one(self) -> bool:
        if not isinstance(self._target, QTextEdit):
            return False
        query = self.find_edit.text()
        if not query:
            return False
        rep = self.replace_edit.text()
        cursor = self._target.textCursor()
        selected = cursor.selectedText()
        matches_sel = (
            selected == query
            if self.case_check.isChecked()
            else selected.lower() == query.lower()
        )
        if matches_sel:
            cursor.insertText(rep)
            self._target.setTextCursor(cursor)
        return self.find_next()

    def replace_all(self) -> int:
        if not isinstance(self._target, QTextEdit):
            return 0
        query = self.find_edit.text()
        if not query:
            return 0
        rep = self.replace_edit.text()
        text = self._target.toPlainText()
        if self.case_check.isChecked():
            count = text.count(query)
            if count:
                new_text = text.replace(query, rep)
        else:
            import re
            pattern = re.compile(re.escape(query), re.IGNORECASE)
            new_text, count = pattern.subn(lambda _m: rep, text)
        if count > 0:
            cursor = self._target.textCursor()
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(new_text)
            cursor.endEditBlock()
            self._target.setTextCursor(cursor)
        self.status_lbl.setText(f"Replaced {count}")
        return count

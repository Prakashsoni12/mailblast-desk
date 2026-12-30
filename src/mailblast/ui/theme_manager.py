"""Theme management supporting Light (Gmail-like), Dark, and System-Adaptive modes."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

LIGHT_QSS = """
QMainWindow, QWidget, QDialog, QMessageBox {
    background-color: #F6F8FC;
    color: #1F1F1F;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}
QScrollArea, QScrollArea > QWidget > QWidget {
    background-color: #F6F8FC;
    border: none;
}
#Sidebar {
    background-color: #EAF1FB;
    border-right: 1px solid #DCE3EE;
}
#SidebarTitle {
    font-size: 15px;
    font-weight: 700;
    color: #0B57D0;
    padding: 10px 12px;
}
QPushButton#NavButton {
    text-align: left;
    padding: 9px 14px;
    border: none;
    border-radius: 16px;
    background-color: transparent;
    color: #1F1F1F;
    font-weight: 500;
}
QPushButton#NavButton:hover {
    background-color: #DCE6F7;
}
QPushButton#NavButton:checked {
    background-color: #C2E7FF;
    color: #001D35;
    font-weight: 600;
}
QPushButton#SubNavButton {
    text-align: left;
    padding: 7px 14px 7px 26px;
    border: none;
    border-radius: 14px;
    background-color: transparent;
    color: #1F1F1F;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#SubNavButton:hover {
    background-color: #DCE6F7;
}
QPushButton#SubNavButton:checked {
    background-color: #C2E7FF;
    color: #001D35;
    font-weight: 600;
}
QPushButton#CategoryTab {
    text-align: left;
    padding: 8px 14px;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    background-color: transparent;
    color: #5F6368;
    font-weight: 500;
}
QPushButton#CategoryTab:hover {
    background-color: #EDF2FA;
    color: #1F1F1F;
}
QPushButton#CategoryTab:checked {
    color: #0B57D0;
    border-bottom: 3px solid #0B57D0;
    font-weight: 600;
}
QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E0E3EB;
    border-radius: 10px;
    margin-top: 12px;
    padding: 14px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #1F1F1F;
}
QLabel, QCheckBox {
    background-color: transparent;
    color: #1F1F1F;
}
QLineEdit, QSpinBox, QComboBox, QTextEdit, QDateTimeEdit {
    background-color: #FFFFFF;
    border: 1px solid #C4C7C5;
    border-radius: 6px;
    padding: 5px 8px;
    color: #1F1F1F;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTextEdit:focus, QDateTimeEdit:focus {
    border: 1.5px solid #0B57D0;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #1F1F1F;
    selection-background-color: #D3E3FD;
    selection-color: #001D35;
}
QPushButton#PrimaryButton {
    background-color: #0B57D0;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 7px 15px;
    font-weight: 600;
}
QPushButton#PrimaryButton:hover {
    background-color: #0842A0;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #C4C7C5;
    border-radius: 8px;
    padding: 6px 12px;
    color: #1F1F1F;
}
QPushButton:hover {
    background-color: #EDF2FA;
}
QTableWidget, QListWidget {
    background-color: #FFFFFF;
    border: 1px solid #E0E3EB;
    border-radius: 8px;
    gridline-color: #EFF2F7;
    color: #1F1F1F;
}
QHeaderView::section {
    background-color: #F2F5FA;
    border: none;
    border-bottom: 1px solid #E0E3EB;
    padding: 6px 8px;
    font-weight: 600;
    color: #1F1F1F;
}
QTabWidget::pane {
    border: 1px solid #E0E3EB;
    background-color: #FFFFFF;
    border-radius: 6px;
}
QTabBar::tab {
    background-color: #EAF1FB;
    color: #1F1F1F;
    padding: 7px 14px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #FFFFFF;
    font-weight: 600;
    color: #0B57D0;
}
#ReaderSubject {
    font-size: 18px;
    font-weight: 500;
    color: #1F1F1F;
    padding: 4px 4px 6px 4px;
    background-color: transparent;
}
QFrame#ReaderCard {
    background-color: #FFFFFF;
    border: 1px solid #E2E6EE;
    border-radius: 10px;
}
QLabel#ReaderSender {
    font-size: 13px;
    color: #0B57D0;
    background-color: transparent;
}
QLabel#ReaderMeta {
    font-size: 12px;
    color: #5F6368;
    background-color: transparent;
}
QLabel#ReaderDate {
    font-size: 12px;
    color: #5F6368;
    background-color: transparent;
}
QFrame#ReaderDivider {
    background-color: #E2E6EE;
    max-width: 1px;
    min-width: 1px;
}
QToolButton#ReaderIconBtn, QPushButton#ReaderIconBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 4px 7px;
    font-size: 14px;
    color: #444746;
}
QToolButton#ReaderIconBtn:hover, QPushButton#ReaderIconBtn:hover {
    background-color: #EDF2FA;
}
QToolButton#ReaderIconBtn::menu-indicator {
    image: none;
}
"""

DARK_QSS = """
QMainWindow, QWidget, QDialog, QMessageBox {
    background-color: #181A1F;
    color: #E3E5E8;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}
QScrollArea, QScrollArea > QWidget > QWidget {
    background-color: #181A1F;
    border: none;
}
#Sidebar {
    background-color: #1F2229;
    border-right: 1px solid #2D313B;
}
#SidebarTitle {
    font-size: 15px;
    font-weight: 700;
    color: #8AB4F8;
    padding: 10px 12px;
}
QPushButton#NavButton {
    text-align: left;
    padding: 9px 14px;
    border: none;
    border-radius: 16px;
    background-color: transparent;
    color: #E3E5E8;
    font-weight: 500;
}
QPushButton#NavButton:hover {
    background-color: #2A2E38;
}
QPushButton#NavButton:checked {
    background-color: #004A77;
    color: #C2E7FF;
    font-weight: 600;
}
QPushButton#SubNavButton {
    text-align: left;
    padding: 7px 14px 7px 26px;
    border: none;
    border-radius: 14px;
    background-color: transparent;
    color: #E3E5E8;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#SubNavButton:hover {
    background-color: #2A2E38;
}
QPushButton#SubNavButton:checked {
    background-color: #004A77;
    color: #C2E7FF;
    font-weight: 600;
}
QPushButton#CategoryTab {
    text-align: left;
    padding: 8px 14px;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    background-color: transparent;
    color: #9AA0A6;
    font-weight: 500;
}
QPushButton#CategoryTab:hover {
    background-color: #2A2E38;
    color: #E3E5E8;
}
QPushButton#CategoryTab:checked {
    color: #8AB4F8;
    border-bottom: 3px solid #8AB4F8;
    font-weight: 600;
}
QGroupBox {
    background-color: #20232A;
    border: 1px solid #2F3440;
    border-radius: 10px;
    margin-top: 12px;
    padding: 14px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #E3E5E8;
}
QLabel, QCheckBox {
    background-color: transparent;
    color: #E3E5E8;
}
QLineEdit, QSpinBox, QComboBox, QTextEdit, QDateTimeEdit {
    background-color: #14161B;
    border: 1px solid #3B404E;
    border-radius: 6px;
    padding: 5px 8px;
    color: #E3E5E8;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QTextEdit:focus, QDateTimeEdit:focus {
    border: 1.5px solid #8AB4F8;
}
QComboBox QAbstractItemView {
    background-color: #20232A;
    color: #E3E5E8;
    selection-background-color: #004A77;
    selection-color: #FFFFFF;
}
QPushButton#PrimaryButton {
    background-color: #1A73E8;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 7px 15px;
    font-weight: 600;
}
QPushButton#PrimaryButton:hover {
    background-color: #1558B0;
}
QPushButton {
    background-color: #262A33;
    border: 1px solid #3B404E;
    border-radius: 8px;
    padding: 6px 12px;
    color: #E3E5E8;
}
QPushButton:hover {
    background-color: #303540;
}
QTableWidget, QListWidget {
    background-color: #20232A;
    border: 1px solid #2F3440;
    border-radius: 8px;
    gridline-color: #2A2E38;
    color: #E3E5E8;
}
QHeaderView::section {
    background-color: #262A33;
    border: none;
    border-bottom: 1px solid #2F3440;
    padding: 6px 8px;
    font-weight: 600;
    color: #E3E5E8;
}
QTabWidget::pane {
    border: 1px solid #2F3440;
    background-color: #20232A;
    border-radius: 6px;
}
QTabBar::tab {
    background-color: #1F2229;
    color: #9AA0A6;
    padding: 7px 14px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background-color: #20232A;
    font-weight: 600;
    color: #8AB4F8;
}
#ReaderSubject {
    font-size: 18px;
    font-weight: 500;
    color: #E8EAED;
    padding: 4px 4px 6px 4px;
    background-color: transparent;
}
QFrame#ReaderCard {
    background-color: #20232A;
    border: 1px solid #2F3440;
    border-radius: 10px;
}
QLabel#ReaderSender {
    font-size: 13px;
    color: #8AB4F8;
    background-color: transparent;
}
QLabel#ReaderMeta {
    font-size: 12px;
    color: #9AA0A6;
    background-color: transparent;
}
QLabel#ReaderDate {
    font-size: 12px;
    color: #9AA0A6;
    background-color: transparent;
}
QFrame#ReaderDivider {
    background-color: #2F3440;
    max-width: 1px;
    min-width: 1px;
}
QToolButton#ReaderIconBtn, QPushButton#ReaderIconBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 4px 7px;
    font-size: 14px;
    color: #C4C7C5;
}
QToolButton#ReaderIconBtn:hover, QPushButton#ReaderIconBtn:hover {
    background-color: #2A2E38;
}
QToolButton#ReaderIconBtn::menu-indicator {
    image: none;
}
"""


def _build_palette(is_dark: bool) -> QPalette:
    pal = QPalette()
    if is_dark:
        pal.setColor(QPalette.ColorRole.Window, QColor("#181A1F"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#E3E5E8"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#20232A"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#262A33"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#E3E5E8"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#262A33"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#E3E5E8"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#1A73E8"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    else:
        pal.setColor(QPalette.ColorRole.Window, QColor("#F6F8FC"))
        pal.setColor(QPalette.ColorRole.WindowText, QColor("#1F1F1F"))
        pal.setColor(QPalette.ColorRole.Base, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#F2F5FA"))
        pal.setColor(QPalette.ColorRole.Text, QColor("#1F1F1F"))
        pal.setColor(QPalette.ColorRole.Button, QColor("#FFFFFF"))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor("#1F1F1F"))
        pal.setColor(QPalette.ColorRole.Highlight, QColor("#D3E3FD"))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#001D35"))
    return pal


def _windows_registry_is_dark() -> bool | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return None


def resolve_effective_theme(theme_mode: str) -> str:
    """Resolve 'system' to 'light' or 'dark' using Windows registry and Qt colorScheme."""
    if theme_mode in ("light", "dark"):
        return theme_mode
    win_dark = _windows_registry_is_dark()
    if win_dark is not None:
        return "dark" if win_dark else "light"
    hints = QGuiApplication.styleHints()
    if hints is not None and hints.colorScheme() == Qt.ColorScheme.Dark:
        return "dark"
    return "light"


def apply_theme(app: QApplication, theme_mode: str) -> str:
    """Apply Fusion style, QPalette, and Light/Dark QSS to the QApplication."""
    app.setStyle("Fusion")
    effective = resolve_effective_theme(theme_mode)
    is_dark = effective == "dark"
    app.setPalette(_build_palette(is_dark))
    app.setStyleSheet(DARK_QSS if is_dark else LIGHT_QSS)
    return effective

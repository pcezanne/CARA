"""Chess Log menu definition for MainWindow."""

from __future__ import annotations

from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import QMenuBar

from app.utils.themed_icon import (
    SVG_CONTEXT_DELETE,
    set_menubar_themable_action_icon,
)


def setup_chess_log_menu(mw, menu_bar: QMenuBar) -> None:
    chess_log_menu = menu_bar.addMenu("Chess Log")
    mw._apply_menu_styling(chess_log_menu)

    mw.clear_chess_log_action = QAction("Clear Chess Log for current game", mw)
    mw.clear_chess_log_action.setShortcut(QKeySequence("Ctrl+Shift+L"))
    set_menubar_themable_action_icon(mw, mw.clear_chess_log_action, SVG_CONTEXT_DELETE)
    mw.clear_chess_log_action.triggered.connect(mw._clear_chess_log_for_current_game)
    chess_log_menu.addAction(mw.clear_chess_log_action)

    mw.export_logged_moments_pdf_action = QAction("Export Logged Moments to PDF…", mw)
    mw.export_logged_moments_pdf_action.triggered.connect(mw._export_logged_moments_pdf)
    chess_log_menu.addAction(mw.export_logged_moments_pdf_action)

    mw.show_saved_shallow_logs_action = QAction("Show Shallow/Vague Logs", mw)
    mw.show_saved_shallow_logs_action.setToolTip(
        "Open stored Check Logs results for this database — shows saved Shallow and Vague chips."
    )
    mw.show_saved_shallow_logs_action.triggered.connect(mw._show_saved_shallow_logs)
    chess_log_menu.addAction(mw.show_saved_shallow_logs_action)

    chess_log_menu.addSeparator()

    mw.highlight_chess_log_moves_action = QAction("Highlight Logged Moments in Moves List", mw)
    mw.highlight_chess_log_moves_action.setCheckable(True)
    mw.highlight_chess_log_moves_action.setChecked(False)
    mw.highlight_chess_log_moves_action.triggered.connect(mw._on_highlight_chess_log_moves_toggled)
    chess_log_menu.addAction(mw.highlight_chess_log_moves_action)

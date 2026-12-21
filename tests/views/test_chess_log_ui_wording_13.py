"""#13: exact Chess Log UI wording — four Whys, tab name, log wording, menu case.

Each test pins one user-visible string so the manual's quotes stay in step with the app.
Menu labels and dialog titles keep their Title Case (the part-C case change was reverted).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT = Path(__file__).resolve().parents[2]


def _qt_starts_cleanly() -> bool:
    probe = (
        "import os; os.environ.setdefault('QT_QPA_PLATFORM','offscreen'); "
        "from PyQt6.QtWidgets import QApplication; a = QApplication([]); print('ok')"
    )
    try:
        result = subprocess.run([sys.executable, "-c", probe], capture_output=True, timeout=10, cwd=str(_ROOT))
        return result.returncode == 0 and b"ok" in result.stdout
    except Exception:
        return False


_QT_OK = _qt_starts_cleanly()
requires_qt = unittest.skipUnless(_QT_OK, "Qt platform plugin unavailable")

if _QT_OK:
    from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow
    _APP = QApplication.instance() or QApplication(sys.argv[:1])

MAINLINE_PGN = (
    '[Event "T"][Site "?"][Date "2026.01.01"]'
    '[Round "?"][White "W"][Black "B"][Result "*"]\n\n'
    "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *\n"
)


def _config() -> dict:
    return json.loads((_ROOT / "app" / "config" / "config.json").read_text(encoding="utf-8"))


def _labels(widget) -> list:
    return [lbl.text() for lbl in widget.findChildren(QLabel)]


@requires_qt
class TestChessLogMenuLabels(unittest.TestCase):
    def test_menu_bar_labels(self):
        from app.views.menus.chess_log_menu import setup_chess_log_menu
        mw = QMainWindow()
        for name in ("_clear_chess_log_for_current_game",
                     "_export_logged_moments_pdf", "_show_saved_shallow_logs"):
            setattr(mw, name, lambda *a, **k: None)
        mw._apply_menu_styling = lambda menu: None
        mw.config = {}
        setup_chess_log_menu(mw, mw.menuBar())
        self.assertFalse(hasattr(mw, "chess_log_settings_action"))
        self.assertEqual(mw.clear_chess_log_action.text(), "Clear Chess Log for current game")
        # #104: there is no separate save step, so no Save items and no save shortcut.
        self.assertFalse(hasattr(mw, "save_chess_log_action"))
        self.assertFalse(hasattr(mw, "save_all_chess_logs_action"))
        chess_log_menu = next(a.menu() for a in mw.menuBar().actions() if a.text() == "Chess Log")
        menu_texts = [a.text() for a in chess_log_menu.actions() if not a.isSeparator()]
        self.assertFalse([t for t in menu_texts if t.startswith("Save Chess Log")])
        shortcuts = [a.shortcut().toString() for a in chess_log_menu.actions()]
        self.assertNotIn("Ctrl+Alt+L", shortcuts)
        self.assertEqual(mw.export_logged_moments_pdf_action.text(), "Export Logged Moments to PDF…")
        self.assertFalse(hasattr(mw, "show_all_chess_logs_action"))
        self.assertNotIn("Show Logged Moments for All Games", menu_texts)
        # #106: sits after Clear Chess Log, before Show Shallow/Vague Logs; no shortcut.
        self.assertEqual(
            menu_texts[menu_texts.index("Clear Chess Log for current game") + 1:][:2],
            ["Export Logged Moments to PDF…", "Show Shallow/Vague Logs"],
        )
        self.assertTrue(mw.export_logged_moments_pdf_action.shortcut().isEmpty())
        self.assertEqual(mw.show_saved_shallow_logs_action.text(), "Show Shallow/Vague Logs")
        self.assertFalse(hasattr(mw, "highlight_chess_log_moves_action"))

    def test_tab_context_menu_labels(self):
        from PyQt6.QtWidgets import QWidget
        from app.views.menus.chess_log_tab_context_menu import build_chess_log_tab_context_menu
        view = QWidget()
        view._config = {}
        for name in ("_copy_section_to_clipboard", "_copy_log_to_clipboard",
                     "_export_pdf_report", "_export_narrative_pdf"):
            setattr(view, name, lambda *a, **k: None)
        menu = build_chess_log_tab_context_menu(view, section_name="narrative")
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(texts, ["Copy section to clipboard", "Copy log to clipboard",
                                 "Export PDF Report", "Export Narrative Summary"])

    def test_moves_list_context_menu_source(self):
        """The Moves List context menu builds its Chess Log entries from these literals."""
        src = (_ROOT / "app" / "views" / "detail_moveslist_view.py").read_text(encoding="utf-8")
        self.assertIn('menu.addAction("Log this moment…")', src)
        self.assertIn('menu.addAction("Show Logged Moments")', src)
        self.assertIn('menu.addAction("Clear Logged Moments")', src)
        self.assertLess(src.index('menu.addAction("Show Logged Moments")'),
                        src.index('menu.addAction("Clear Logged Moments")'))


@requires_qt
class TestLogWording(unittest.TestCase):
    def test_dialog_shows_the_four_whys_and_no_also_logged_line(self):
        from app.views.dialogs.moment_dialog import MomentDialog
        from app.utils.chess_log_prompts import THREE_BY_THREE_PROMPTS
        dlg = MomentDialog(config={}, move_number=2, san="e5", is_white=False,
                           existing_entries=[{"preset": "3x3", "cat": "Why1", "why": "Reason"}])
        labels = _labels(dlg)
        self.assertEqual([t for t in labels if t.startswith("Also ")], [])
        for prompt in THREE_BY_THREE_PROMPTS.values():
            self.assertIn(prompt, labels)

    def test_extra_moment_confirmation_body(self):
        from app.controllers.chess_log_controller import ChessLogController
        with patch("app.views.dialogs.confirmation_dialog.ConfirmationDialog.show_confirmation",
                   return_value=True) as conf:
            ChessLogController._confirm_extra_moment(types.SimpleNamespace(config={}))
        _cfg, title, message, _parent = conf.call_args[0]
        self.assertEqual(title, "Chess Log — More than three moments?")
        self.assertTrue(message.startswith("You already have three logged moments in this game. "), message)

    def _show_tags(self, paths_data):
        from app.models.database_model import GameData
        from app.views.dialogs.show_tags_dialog import ShowTagsDialog
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = paths_data
        ctrl.game_has_any_tags.return_value = bool(paths_data)
        return ShowTagsDialog({}, GameData(game_number=1, pgn=MAINLINE_PGN), ctrl)

    def test_no_logged_moments_found(self):
        self.assertIn("No logged moments found.", _labels(self._show_tags({})))

    def test_logged_moments_single_game_title(self):
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        dlg = self._show_tags({"0": [S.make_entry("3x3", "Why4", "x")]})
        self.assertEqual(dlg.windowTitle(), "Logged Moments")

    def test_orphan_notice_logged_moments(self):
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        dlg = self._show_tags({"0": [S.make_entry("3x3", "Why4", "ok")],
                               "99.0": [S.make_entry("3x3", "Why1", "orphan")],
                               "98.0": [S.make_entry("3x3", "Why1", "orphan 2")]})
        notices = [t for t in _labels(dlg) if "could not be located" in t]
        self.assertEqual(notices, ["Note: 2 logged moments could not be located "
                                   "— the game's moves may have been edited after logging."])

    def test_orphan_notice_source_in_check_logs_dialog(self):
        src = (_ROOT / "app" / "views" / "dialogs" / "show_shallow_tags_dialog.py").read_text(encoding="utf-8")
        self.assertIn('f"Note: {orphan_count} logged moment{s} could not be located "', src)
        self.assertIn("may have been edited after logging.", src)
        self.assertNotIn("tagged moment", src)


@requires_qt
class TestShallowVagueLogsTitles(unittest.TestCase):
    def _fake(self, games, ctrl):
        db = MagicMock()
        db.get_all_games.return_value = games
        fake = MagicMock()
        fake.config = _config()
        fake.controller.get_database_controller.return_value.get_active_database.return_value = db
        fake.controller.get_chess_log_controller.return_value = ctrl
        return fake

    def test_no_logged_games_message_title(self):
        from app.main_window import MainWindow
        from app.models.database_model import GameData
        fake = self._fake([GameData(game_number=1, pgn=MAINLINE_PGN)], MagicMock())
        with patch("app.views.dialogs.message_dialog.MessageDialog.show_information") as info:
            MainWindow._show_saved_shallow_logs(fake)
        self.assertEqual(info.call_args[0][1], "Shallow/Vague Logs")

    def test_no_saved_results_message_title(self):
        from app.main_window import MainWindow
        from app.models.database_model import GameData
        game = GameData(game_number=1, pgn=MAINLINE_PGN)
        game.has_chess_log_tags = True
        ctrl = MagicMock()
        ctrl.has_any_checked_answer.return_value = False
        with patch("app.views.dialogs.message_dialog.MessageDialog.show_information") as info:
            MainWindow._show_saved_shallow_logs(self._fake([game], ctrl))
        self.assertEqual(info.call_args[0][1], "Shallow/Vague Logs")

    def test_dialog_window_title(self):
        from app.main_window import MainWindow
        from app.models.database_model import GameData
        game = GameData(game_number=1, pgn=MAINLINE_PGN)
        game.has_chess_log_tags = True
        ctrl = MagicMock()
        ctrl.has_any_checked_answer.return_value = True
        ctrl.get_shallow_vague_keys.return_value = (frozenset({("k",)}), frozenset())
        with patch("app.views.dialogs.show_shallow_tags_dialog.ShowShallowTagsDialog") as dlg:
            MainWindow._show_saved_shallow_logs(self._fake([game], ctrl))
        self.assertEqual(dlg.call_args.kwargs["window_title"], "Shallow/Vague Logs")


class TestConfigWording(unittest.TestCase):
    def test_nothing_flagged_wording_has_no_save_explanation(self):
        none_found = _config()["ui"]["dialogs"]["chess_log_messages"]["shallow_notes"]["none_found"]
        self.assertEqual(none_found["message_template"], "No shallow notes or vague lessons found — great job.")
        self.assertNotIn("save_explanation", none_found)

    def test_help_text_names_menu_item(self):
        help_text = _config()["ui"]["dialogs"]["shallow"]["help_text"]
        self.assertIn("untick Ignore in Show Logged Moments and click Save.", help_text)


@requires_qt
class TestTabCopyAndExport(unittest.TestCase):
    def test_copy_section_has_no_chart_branch(self):
        from app.views.detail_chess_log_tab_view import DetailChessLogTabView
        view = DetailChessLogTabView(config={})
        with patch.object(QApplication.clipboard(), "setText") as set_text:
            view._copy_section_to_clipboard("chart_CLAMP")
        set_text.assert_not_called()

    def test_html_report_has_no_chart_lines(self):
        from app.services.chess_log_html_service import ChessLogHTMLService
        html = ChessLogHTMLService({}).report_html("Active Database", "", [])
        self.assertNotIn("Category chart", html)
        self.assertNotIn("Charts", html)

    def test_html_report_title_is_chess_log_with_no_player(self):
        from app.services.chess_log_html_service import ChessLogHTMLService
        html = ChessLogHTMLService({}).report_html("Active Database", "", [])
        self.assertIn("<strong>Chess Log</strong></h2>", html)
        self.assertNotIn("Chess Log &#8212;", html)
        self.assertNotIn("Player:", html)

    def test_view_source_has_no_chart_wording(self):
        src = (_ROOT / "app" / "views" / "detail_chess_log_tab_view.py").read_text(encoding="utf-8")
        self.assertNotIn("Category chart", src)
        self.assertNotIn("Charts tab", src)

    def test_export_pdf_file_dialog_title(self):
        src = (_ROOT / "app" / "views" / "detail_chess_log_tab_view.py").read_text(encoding="utf-8")
        self.assertIn('self, "Export PDF Report", suggested', src)
        self.assertIn('self, "Export Narrative Summary", suggested', src)


if __name__ == "__main__":
    unittest.main()

"""#106: Chess Log → Export Logged Moments to PDF… and the shared logged-moment row builder."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

import chess

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _qt_starts_cleanly() -> bool:
    probe = (
        "import os; os.environ.setdefault('QT_QPA_PLATFORM','offscreen'); "
        "from PyQt6.QtWidgets import QApplication; a = QApplication([]); print('ok')"
    )
    try:
        r = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, timeout=10,
            cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
        )
        return r.returncode == 0 and b"ok" in r.stdout
    except Exception:
        return False


_QT_OK = _qt_starts_cleanly()
requires_qt = unittest.skipUnless(_QT_OK, "Qt platform plugin unavailable")

if _QT_OK:
    from PyQt6.QtWidgets import QApplication, QMainWindow
    _APP = QApplication.instance() or QApplication(sys.argv[:1])

PGN = (
    '[Event "T"][Site "?"][Date "2026.01.01"][Round "?"]'
    '[White "{w}"][Black "{b}"][Result "*"]\n\n'
    "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *\n"
)

_BEST = "app.views.dialogs.logged_moments.resolve_best_move_for_path"


def _game(number: int, white: str, black: str, logged: bool = True):
    from app.models.database_model import GameData
    g = GameData(game_number=number, pgn=PGN.format(w=white, b=black), white=white, black=black)
    g.has_chess_log_tags = logged
    return g


def _entry(preset, cat, why="", **kw):
    from app.services.chess_log_storage_service import ChessLogStorageService as S
    return S.make_entry(preset, cat, why, **kw)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rich_tags() -> dict:
    """3x3 moments; Shallow, Vague and Ignored chips; a Black move; an orphan."""
    return {
        # White's first move: Shallow, Ignored Shallow, plain and Vague answers.
        "0": [
            _entry("3x3", "Why1", "I rushed", is_shallow=True),
            _entry("3x3", "Why2", "too fast", is_shallow=True,
                   ignore_shallow=True, ignore_text_hash=_hash("too fast")),
            _entry("3x3", "Why3", "looked at checks"),
            _entry("3x3", "Why4", "be careful", is_vague=True),
        ],
        # Black's reply: an Ignored Vague chip.
        "0.0": [
            _entry("3x3", "Why4", "took without thinking", is_vague=True,
                   ignore_shallow=True, ignore_text_hash=_hash("took without thinking")),
        ],
        # Black's second move, with a best move: a plain row.
        "0.0.0.0": [_entry("3x3", "Why4", "plain note")],
        # Does not resolve in this game.
        "99.0": [_entry("3x3", "Why1", "orphan")],
    }


def _best_move_stub(game, path_key, played_move, pgn_game=None):
    return chess.Move.from_uci("g1f3") if path_key == "0.0.0.0" else None


class TestMenu(unittest.TestCase):
    @requires_qt
    def test_item_text_position_and_old_item_gone(self):
        from app.views.menus.chess_log_menu import setup_chess_log_menu
        mw = QMainWindow()
        for name in ("_clear_chess_log_for_current_game",
                     "_export_logged_moments_pdf", "_show_saved_shallow_logs"):
            setattr(mw, name, lambda *a, **k: None)
        mw._on_highlight_chess_log_moves_toggled = lambda checked=False: None
        mw._apply_menu_styling = lambda menu: None
        mw.config = {}
        setup_chess_log_menu(mw, mw.menuBar())
        menu = next(a.menu() for a in mw.menuBar().actions() if a.text() == "Chess Log")
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]
        i = texts.index("Export Logged Moments to PDF…")
        self.assertEqual(texts[i - 1], "Clear Chess Log for current game")
        self.assertEqual(texts[i + 1], "Show Shallow/Vague Logs")
        self.assertNotIn("Show Logged Moments for All Games", texts)
        # No Chess Log Settings (the Method choice) and no Time series settings.
        self.assertNotIn("Chess Log Settings…", texts)
        self.assertFalse([t for t in texts if "Time series" in t or "chart" in t.lower()])
        self.assertEqual(texts, [
            "Clear Chess Log for current game",
            "Export Logged Moments to PDF…",
            "Show Shallow/Vague Logs",
            "Highlight Logged Moments in Moves List",
        ])
        self.assertFalse(hasattr(mw, "show_all_chess_logs_action"))
        self.assertTrue(mw.export_logged_moments_pdf_action.shortcut().isEmpty())
        self.assertTrue(mw.export_logged_moments_pdf_action.icon().isNull())


def _fake_window(games, ctrl=None, active=True):
    db = MagicMock()
    db.get_all_games.return_value = games
    dbc = MagicMock()
    dbc.get_active_database.return_value = db if active else None
    fake = MagicMock()
    fake.config = {}
    fake.controller.get_database_controller.return_value = dbc
    fake.controller.get_chess_log_controller.return_value = ctrl or MagicMock()
    return fake


class TestHandler(unittest.TestCase):
    def _run(self, fake):
        from app.main_window import MainWindow
        MainWindow._export_logged_moments_pdf(fake)

    def test_no_active_database(self):
        fake = _fake_window([], active=False)
        with patch("PyQt6.QtWidgets.QFileDialog.getSaveFileName") as dlg:
            self._run(fake)
        fake.controller.set_status.assert_called_once_with("No active database")
        dlg.assert_not_called()

    def test_no_logged_games(self):
        fake = _fake_window([_game(1, "A", "B", logged=False)])
        with patch("PyQt6.QtWidgets.QFileDialog.getSaveFileName") as dlg:
            self._run(fake)
        fake.controller.set_status.assert_called_once_with("No logged games in the active database")
        dlg.assert_not_called()

    @requires_qt
    def test_all_moments_orphaned_says_so_and_opens_no_file_dialog(self):
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = {"99.0": [_entry("3x3", "Why1", "orphan")]}
        fake = _fake_window([_game(1, "A", "B")], ctrl)
        with patch("PyQt6.QtWidgets.QFileDialog.getSaveFileName") as dlg, \
                patch("app.services.chess_log_pdf_service.ChessLogPDFService.export_tags") as exp:
            self._run(fake)
        fake.controller.set_status.assert_called_once_with(
            "No logged moments could be located in the active database"
        )
        dlg.assert_not_called()
        exp.assert_not_called()

    @requires_qt
    def test_cancel_writes_nothing(self):
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = {"0": [_entry("3x3", "Why1", "x")]}
        fake = _fake_window([_game(1, "A", "B")], ctrl)
        with patch("PyQt6.QtWidgets.QFileDialog.getSaveFileName", return_value=("", "")), \
                patch("app.services.chess_log_pdf_service.ChessLogPDFService.export_tags") as exp:
            self._run(fake)
        exp.assert_not_called()
        fake.controller.set_status.assert_not_called()

    @requires_qt
    def test_failure_shows_warning_not_success(self):
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = {"0": [_entry("3x3", "Why1", "x")]}
        fake = _fake_window([_game(1, "A", "B")], ctrl)
        with patch("PyQt6.QtWidgets.QFileDialog.getSaveFileName", return_value=("/x/out.pdf", "")), \
                patch("app.services.chess_log_pdf_service.ChessLogPDFService.export_tags",
                      return_value=False), \
                patch("app.views.dialogs.message_dialog.MessageDialog.show_warning") as warn:
            self._run(fake)
        warn.assert_called_once_with(fake.config, "Chess Log", "The PDF could not be written.", fake)
        fake.controller.set_status.assert_not_called()

    @requires_qt
    def test_success_exports_the_shared_functions_groups(self):
        from pathlib import Path
        from app.views.dialogs.logged_moments import build_logged_moment_groups
        g1, g2 = _game(1, "Alice", "Bob"), _game(2, "Carol", "Dave")
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = _rich_tags()
        fake = _fake_window([g1, g2], ctrl)
        with patch("PyQt6.QtWidgets.QFileDialog.getSaveFileName",
                   return_value=("/x/out.pdf", "")) as picker, \
                patch("app.services.chess_log_pdf_service.ChessLogPDFService.export_tags",
                      return_value=True) as exp, \
                patch(_BEST, side_effect=_best_move_stub):
            self._run(fake)
            expected = build_logged_moment_groups([g1, g2], ctrl)
        self.assertEqual(picker.call_args[0][1], "Export to PDF")
        self.assertEqual(picker.call_args[0][3], "PDF Files (*.pdf)")
        exp.assert_called_once()
        self.assertEqual(exp.call_args[0][0], Path("/x/out.pdf"))
        self.assertEqual(exp.call_args[0][1], expected)
        fake.controller.set_status.assert_called_once_with("Logged moments exported to PDF")


@requires_qt
class TestSharedBuilder(unittest.TestCase):
    def test_groups_cover_logged_games_in_order_and_skip_empty_ones(self):
        from app.views.dialogs.logged_moments import build_logged_moment_groups
        g1, g2, g3 = _game(1, "Alice", "Bob"), _game(2, "Carol", "Dave"), _game(3, "Eve", "Finn")
        tags = {1: {"0": [_entry("3x3", "Why1", "a")]}, 2: {}, 3: {"0": [_entry("3x3", "Why1", "c")]}}
        ctrl = MagicMock()
        ctrl.get_tags_for_game.side_effect = lambda g: tags[g.game_number]
        groups = build_logged_moment_groups([g1, g2, g3], ctrl)
        self.assertEqual([g["header"].split(" - ")[0] for g in groups], ["Alice", "Eve"])

    def test_orphans_are_left_out(self):
        from app.views.dialogs.logged_moments import build_logged_moment_rows
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = _rich_tags()
        rows, orphans = build_logged_moment_rows(_game(1, "A", "B"), ctrl)
        self.assertEqual(orphans, 1)
        self.assertNotIn("99.0", [r.path_key for r in rows])

    def test_dialog_groups_equal_shared_groups_without_edits(self):
        from app.views.dialogs.logged_moments import build_logged_moment_groups
        from app.views.dialogs.show_tags_dialog import ShowTagsDialog
        game = _game(1, "Alice", "Bob")
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = _rich_tags()
        with patch(_BEST, side_effect=_best_move_stub):
            dialog_groups = ShowTagsDialog({}, game, ctrl)._build_tag_groups()
            shared_groups = build_logged_moment_groups([game], ctrl)
        self.assertEqual(dialog_groups, shared_groups)

        # The fixture really exercises what the issue lists.
        rows = shared_groups[0]["rows"]
        self.assertEqual({r.preset for r in rows}, {"3x3"})
        self.assertTrue(any(e.get("ignore_shallow") for r in rows for e in r.entries))
        self.assertTrue(any(r.best_move is not None for r in rows))
        self.assertTrue(any(r.is_flipped for r in rows))
        self.assertTrue(any(r.shallow_cats for r in rows))
        self.assertTrue(any(r.vague_cats for r in rows))
        self.assertTrue(all(r.move_label != r.fen for r in rows))
        self.assertEqual(len(rows), 3)  # one each at "0", "0.0" and "0.0.0.0"; orphan left out in both

    def test_dialog_edit_is_the_only_difference(self):
        from app.views.dialogs.logged_moments import build_logged_moment_groups
        from app.views.dialogs.show_tags_dialog import ShowTagsDialog
        game = _game(1, "Alice", "Bob")
        ctrl = MagicMock()
        ctrl.get_tags_for_game.return_value = {"0": [_entry("3x3", "Why1", "old")]}
        dlg = ShowTagsDialog({}, game, ctrl)
        dlg._row_widgets[0]._why_texts["Why1"].setPlainText("new")
        self.assertEqual(dlg._build_tag_groups()[0]["rows"][0].entries[0]["why"], "new")
        self.assertEqual(build_logged_moment_groups([game], ctrl)[0]["rows"][0].entries[0]["why"], "old")


if __name__ == "__main__":
    unittest.main()

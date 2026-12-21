"""#110: OK in Log this moment with every answer blank removes an existing moment.

Controller tests (remove_moment_at_active_path) need no Qt; the caller tests drive the
real DetailMovesListView._on_tag_moment offscreen with the dialog and confirmation patched.
Invented data only.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.controllers.chess_log_controller import ChessLogController
from app.models.database_model import GameData
from app.services.chess_log_storage_service import ChessLogStorageService as CLS

PGN = (
    '[Event "Test"]\n[Site "?"]\n[Date "2026.08.24"]\n'
    '[Round "?"]\n[White "White"]\n[Black "Black"]\n[Result "*"]\n\n'
    '1. e4 e5 2. Nf3 *\n'
)
KEY = "0"  # path_key of the first mainline move; the same key the wiring tests use


def _entry(preset="3x3", cat="Why1", why="invented answer"):
    return CLS.make_entry(preset, cat, why)


def _make(path=(0,)):
    game = GameData(game_number=1, pgn=PGN)
    gm = MagicMock()
    gm.active_game = game
    gm.get_active_path.return_value = path
    gm.active_game_changed = MagicMock()
    gm.metadata_updated = MagicMock()
    gc = MagicMock()
    gc.get_game_model.return_value = gm
    ctrl = ChessLogController({}, gc)
    return ctrl, gm, gc, game


def _log_moment(ctrl, whys=("one", "two")):
    entries = [{"preset": "3x3", "cat": f"Why{i + 1}", "why": w} for i, w in enumerate(whys)]
    with patch("app.controllers.chess_log_controller.encode_path", return_value=KEY):
        assert ctrl.add_moment_at_active_path(entries)


def _remove(ctrl):
    with patch("app.controllers.chess_log_controller.encode_path", return_value=KEY):
        return ctrl.remove_moment_at_active_path()


class TestRemoveMomentController(unittest.TestCase):
    def test_removes_the_3x3_entries_and_deletes_the_key(self):
        ctrl, _, _, game = _make()
        _log_moment(ctrl)
        self.assertTrue(_remove(ctrl))
        self.assertNotIn(KEY, ctrl._cached_paths_data)
        self.assertFalse(game.has_chess_log_tags)

    def test_keeps_entries_of_another_preset_at_the_same_path(self):
        ctrl, _, _, game = _make()
        _log_moment(ctrl)
        ctrl._cached_paths_data[KEY] = ctrl._cached_paths_data[KEY] + [_entry("CLAMP", "M", "old")]
        self.assertTrue(_remove(ctrl))
        self.assertEqual([e["preset"] for e in ctrl._cached_paths_data[KEY]], ["CLAMP"])
        self.assertEqual([e["preset"] for e in CLS.load_tags(game)[KEY]], ["CLAMP"])

    def test_removal_survives_a_store_load_round_trip(self):
        ctrl, _, _, game = _make()
        _log_moment(ctrl)
        self.assertIn(KEY, CLS.load_tags(game))
        self.assertTrue(_remove(ctrl))
        self.assertEqual(CLS.load_tags(game), {})
        reloaded = GameData(game_number=1, pgn=game.pgn)
        self.assertEqual(CLS.load_tags(reloaded), {})
        self.assertFalse(CLS.has_moments(__import__("chess.pgn", fromlist=["x"]).read_game(
            __import__("io").StringIO(game.pgn)).headers))

    def test_other_paths_are_left_alone(self):
        ctrl, _, _, game = _make()
        _log_moment(ctrl)
        ctrl._cached_paths_data["0.0"] = [_entry(cat="Why2", why="elsewhere")]
        self.assertTrue(_remove(ctrl))
        self.assertEqual(list(ctrl._cached_paths_data), ["0.0"])

    def test_failed_write_returns_false_and_restores_the_cache(self):
        ctrl, _, _, game = _make()
        _log_moment(ctrl)
        with patch.object(CLS, "store_tags", return_value=False), \
             patch.object(CLS, "clear_tags", return_value=False):
            self.assertFalse(_remove(ctrl))
        self.assertIn(KEY, ctrl._cached_paths_data)
        self.assertEqual(len(ctrl._cached_paths_data[KEY]), 2)
        self.assertIn(KEY, CLS.load_tags(game))

    def test_no_3x3_entry_returns_true_and_writes_nothing(self):
        ctrl, _, _, game = _make()
        ctrl._cached_game_id = id(game)
        pgn_before = game.pgn
        with patch.object(ctrl, "_save_single_game") as save, \
             patch.object(ctrl, "_write_store") as write:
            self.assertTrue(_remove(ctrl))
        save.assert_not_called()
        write.assert_not_called()
        self.assertEqual(game.pgn, pgn_before)

    def test_no_active_game_returns_false(self):
        ctrl, gm, _, _ = _make()
        gm.active_game = None
        self.assertFalse(ctrl.remove_moment_at_active_path())


def _qt_ok() -> bool:
    probe = ("import os; os.environ.setdefault('QT_QPA_PLATFORM','offscreen'); "
             "from PyQt6.QtWidgets import QApplication; a = QApplication([]); print('ok')")
    try:
        r = subprocess.run([sys.executable, "-c", probe], capture_output=True, timeout=10,
                           cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
        return r.returncode == 0 and b"ok" in r.stdout
    except Exception:
        return False


_QT = _qt_ok()
if _QT:
    from PyQt6.QtCore import QModelIndex
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication(sys.argv[:1])
    from app.models.moveslist_model import MovesListModel
    from app.views.detail_moveslist_view import DetailMovesListView

CONFIRM = "app.views.dialogs.confirmation_dialog.ConfirmationDialog.show_confirmation"
WARN = "app.views.dialogs.message_dialog.MessageDialog.show_warning"
TAG = "app.views.dialogs.moment_dialog.MomentDialog.tag_moment"
STATUS = "app.services.progress_service.ProgressService.set_status"
FAILED_TEXT = ("The moment was NOT removed. Writing the change into the game failed, "
               "so the moment is unchanged.")


@unittest.skipUnless(_QT, "Qt not available")
class TestOnTagMomentBlankOk(unittest.TestCase):
    def _setup(self, with_moment=True):
        ctrl, gm, gc, game = _make()
        if with_moment:
            _log_moment(ctrl)
        else:
            ctrl._cached_game_id = id(game)
        view = DetailMovesListView(config={})
        view._chess_log_controller = ctrl
        view._game_model = gm
        view._game_controller = gc
        gc.navigate_to_ply.return_value = True
        move = MagicMock(white_move="e4", black_move="e5", move_number=1)
        mlm = MagicMock()
        mlm.get_move.return_value = move
        view._moveslist_model = mlm
        return view, ctrl

    def _drive(self, view, ctrl, tag_result, confirm=True, remove=None):
        index = MagicMock(spec=QModelIndex)
        index.isValid.return_value = True
        index.row.return_value = 0
        index.column.return_value = MovesListModel.COL_WHITE
        with patch("app.controllers.chess_log_controller.encode_path", return_value=KEY), \
             patch(TAG, return_value=tag_result), \
             patch(CONFIRM, return_value=confirm) as conf, \
             patch(WARN) as warn, \
             patch(STATUS) as status, \
             patch.object(ctrl, "should_confirm_extra_moment", return_value=True), \
             patch.object(ctrl, "remove_moment_at_active_path",
                          wraps=ctrl.remove_moment_at_active_path if remove is None else None,
                          **({"return_value": remove} if remove is not None else {})) as rem:
            view._on_tag_moment(index)
        return conf, warn, status, rem

    def test_ok_blank_on_existing_moment_confirmed_removes_it(self):
        view, ctrl = self._setup()
        conf, warn, status, rem = self._drive(view, ctrl, [], confirm=True)
        conf.assert_called_once()
        self.assertEqual(conf.call_args.args[1:3], ("Chess Log", "Remove the logged moment on 1. e4?"))
        rem.assert_called_once()
        warn.assert_not_called()
        self.assertTrue(any("Logged moment removed" in str(c) for c in status.call_args_list))
        self.assertNotIn(KEY, ctrl._cached_paths_data)

    def test_ok_blank_declined_leaves_the_moment_and_does_not_remove(self):
        view, ctrl = self._setup()
        conf, warn, status, rem = self._drive(view, ctrl, [], confirm=False)
        conf.assert_called_once()
        rem.assert_not_called()
        status.assert_not_called()
        self.assertEqual(len(ctrl._cached_paths_data[KEY]), 2)

    def test_ok_blank_on_new_moment_asks_nothing_and_calls_nothing(self):
        view, ctrl = self._setup(with_moment=False)
        with patch.object(ctrl, "add_moment_at_active_path") as add:
            conf, warn, status, rem = self._drive(view, ctrl, [])
        conf.assert_not_called()
        rem.assert_not_called()
        add.assert_not_called()
        self.assertEqual(ctrl._cached_paths_data, {})

    def test_cancel_asks_nothing_and_changes_nothing(self):
        view, ctrl = self._setup()
        with patch.object(ctrl, "add_moment_at_active_path") as add:
            conf, warn, status, rem = self._drive(view, ctrl, None)
        conf.assert_not_called()
        rem.assert_not_called()
        add.assert_not_called()
        self.assertEqual(len(ctrl._cached_paths_data[KEY]), 2)

    def test_failed_removal_shows_the_warning_with_the_exact_text(self):
        view, ctrl = self._setup()
        conf, warn, status, rem = self._drive(view, ctrl, [], confirm=True, remove=False)
        warn.assert_called_once()
        self.assertEqual(warn.call_args.args[1:3], ("Chess Log", FAILED_TEXT))
        status.assert_not_called()


if __name__ == "__main__":
    unittest.main()

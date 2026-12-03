"""Wiring and pre-fill tests for Log this Moment (#76).

Tests here drive the real entry point (_on_tag_moment) and the real MomentDialog
offscreen to confirm the correct preset is passed end-to-end.

Requires Qt (offscreen).  All tests are gated on _QT_AVAILABLE.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _qt_starts_cleanly() -> bool:
    probe = (
        "import os; os.environ.setdefault('QT_QPA_PLATFORM','offscreen'); "
        "from PyQt6.QtWidgets import QApplication; a = QApplication([]); print('ok')"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            timeout=10,
            cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
        )
        return result.returncode == 0 and b"ok" in result.stdout
    except Exception:
        return False


_QT_AVAILABLE = _qt_starts_cleanly()

if _QT_AVAILABLE:
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import QModelIndex

    _app = QApplication.instance() or QApplication(sys.argv[:1])

    from app.controllers.chess_log_controller import ChessLogController
    from app.models.database_model import GameData
    from app.views.detail_moveslist_view import DetailMovesListView
    from app.views.dialogs.moment_dialog import MomentDialog


MINIMAL_PGN = (
    '[Event "Test"]\n[Site "?"]\n[Date "2026.08.24"]\n'
    '[Round "?"]\n[White "White"]\n[Black "Black"]\n[Result "*"]\n\n'
    '1. e4 ( 1. d4 ) e5 2. Nf3 Nc6 *\n'
)


def _make_game(pgn: str = MINIMAL_PGN) -> "GameData":
    return GameData(game_number=1, pgn=pgn)


def _make_chess_log_ctrl(game: "GameData"):
    from app.models.database_model import GameData  # noqa: F401
    gm = MagicMock()
    gm.active_game = game
    gm.get_active_path.return_value = (0,)
    gm.active_game_changed = MagicMock()
    gm.active_game_changed.connect = MagicMock()
    gm.metadata_updated = MagicMock()
    gm.metadata_updated.emit = MagicMock()

    gc = MagicMock()
    gc.get_game_model.return_value = gm

    ctrl = ChessLogController({}, gc)
    ctrl._cached_game_id = id(game)
    return ctrl, gm, gc


@unittest.skipUnless(_QT_AVAILABLE, "Qt not available")
class TestTagMomentWiring(unittest.TestCase):
    """_on_tag_moment opens the 3x3 dialog and passes it only the 3x3 entries at the move.

    Entries of other presets (CLAMP, CCT from earlier versions) stay in the game but are
    not offered to the dialog.
    """

    def _make_view(self, cached):
        game = _make_game()
        ctrl, gm, gc = _make_chess_log_ctrl(game)
        ctrl._cached_paths_data = cached

        view = DetailMovesListView(config={})
        view._chess_log_controller = ctrl
        view._game_model = gm
        view._game_controller = gc

        # Minimal moves-list model mock: one row, white move "e4"
        move_data = MagicMock()
        move_data.white_move = "e4"
        move_data.black_move = None
        move_data.move_number = 1

        mlm = MagicMock()
        mlm.get_move.return_value = move_data
        view._moveslist_model = mlm

        return view, gc

    def _tag_moment(self, view, gc):
        """Drive _on_tag_moment; return the positional args MomentDialog.tag_moment received."""
        captured: list = []

        def fake_tag_moment(*args, **kwargs):
            captured.append(args)
            return None  # simulate Cancel — no entries saved

        index = MagicMock(spec=QModelIndex)
        index.isValid.return_value = True
        index.row.return_value = 0
        from app.models.moveslist_model import MovesListModel
        index.column.return_value = MovesListModel.COL_WHITE

        gc.navigate_to_ply.return_value = True

        with patch("app.controllers.chess_log_controller.encode_path", return_value="0"):
            with patch(
                "app.views.dialogs.moment_dialog.MomentDialog.tag_moment",
                side_effect=fake_tag_moment,
            ):
                with patch.object(
                    view._chess_log_controller,
                    "should_confirm_extra_moment",
                    return_value=True,
                ):
                    view._on_tag_moment(index)
        self.assertEqual(len(captured), 1, "MomentDialog.tag_moment was not called")
        return captured[0]

    def test_dialog_gets_move_and_only_3x3_entries(self):
        view, gc = self._make_view({"0": [
            {"preset": "CLAMP", "cat": "M", "why": "old clamp note"},
            {"preset": "3x3", "cat": "Why4", "why": "kept answer"},
        ]})
        config, move_number, san, is_white, existing, _parent = self._tag_moment(view, gc)
        self.assertEqual((move_number, san, is_white), (1, "e4", True))
        self.assertEqual([(e["preset"], e["cat"]) for e in existing], [("3x3", "Why4")])

    def test_move_with_only_legacy_entries_opens_an_empty_dialog(self):
        view, gc = self._make_view({"0": [{"preset": "CCT", "cat": "Checks", "why": "old"}]})
        *_, existing, _parent = self._tag_moment(view, gc)
        self.assertEqual(existing, [])

    def test_no_preset_is_passed(self):
        view, gc = self._make_view({})
        args = self._tag_moment(view, gc)
        self.assertEqual(len(args), 6)  # config, move_number, san, is_white, existing, parent
        self.assertNotIn("CLAMP", args)
        self.assertNotIn("3x3", args)


@unittest.skipUnless(_QT_AVAILABLE, "Qt not available")
class TestMomentDialogPrefill(unittest.TestCase):
    """MomentDialog pre-fills the 3x3 answers already logged at the move."""

    def test_existing_answers_prefilled_and_returned(self):
        existing = [
            {"preset": "3x3", "cat": "Why1", "why": "Loose bishop"},
            {"preset": "3x3", "cat": "Why4", "why": "Count defenders"},
        ]
        dlg = MomentDialog(
            config={},
            move_number=1,
            san="e4",
            is_white=True,
            existing_entries=existing,
        )
        entries = dlg.get_entries()
        self.assertEqual([(e["preset"], e["cat"], e["why"]) for e in entries],
                         [("3x3", "Why1", "Loose bishop"), ("3x3", "Why4", "Count defenders")])

    def test_dialog_never_mentions_other_logged_entries(self):
        from PyQt6.QtWidgets import QLabel
        dlg = MomentDialog(
            config={},
            move_number=2,
            san="e5",
            is_white=False,
            existing_entries=[
                {"preset": "3x3", "cat": "Why1", "why": "Reason"},
                {"preset": "CLAMP", "cat": "A", "why": "old"},
            ],
        )
        self.assertEqual([l.text() for l in dlg.findChildren(QLabel) if "Also logged" in l.text()], [])


if __name__ == "__main__":
    unittest.main()

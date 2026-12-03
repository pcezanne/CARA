"""#108: CLAMP/CCT moments from earlier versions are ignored by every reader and kept by every writer.

One real ChessLogController over one invented game whose stored payload holds:
  "0"      a CLAMP entry and a 3x3 answer on the same move
  "0.0"    a CCT moment only
  "0.0.0"  a 3x3 moment (Why1 + Why4)
Readers must show only the 3x3 answers; after every kind of write the CLAMP/CCT entries
must still be in the PGN, unchanged.
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.test_chess_log_moment_guards_93 import requires_qt  # noqa: E402

_PGN = (
    '[Event "T"][Site "?"][Date "2026.01.01"][Round "?"]'
    '[White "Alice"][Black "Bob"][Result "*"]\n\n'
    "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *\n"
)
LEGACY_KEYS = ("0", "0.0")


def _env():
    from app.controllers.chess_log_controller import ChessLogController
    from app.models.database_model import GameData
    from app.services.chess_log_storage_service import ChessLogStorageService as S

    game = GameData(game_number=1, pgn=_PGN, white="Alice", black="Bob", date="2026.01.01")
    mk = S.make_entry
    S.store_tags(game, {
        "0": [mk("CLAMP", "M", "old clamp note"), mk("3x3", "Why1", "kept 3x3 answer")],
        "0.0": [mk("CCT", "Checks", "old cct note")],
        "0.0.0": [mk("3x3", "Why1", "second moment why one"), mk("3x3", "Why4", "second lesson")],
    }, {})
    gm = MagicMock()
    gm.active_game = None
    gc = MagicMock()
    gc.get_game_model.return_value = gm
    dc = MagicMock()
    dc.find_database_model_for_game.return_value = MagicMock()
    ctrl = ChessLogController({}, gc, database_controller=dc)
    return game, ctrl, gm


def legacy_in_pgn(game):
    """The CLAMP/CCT entries stored in the game's PGN, as {path_key: [entry without id/created]}."""
    from app.services.chess_log_storage_service import ChessLogStorageService as S
    out = {}
    for pk, entries in S.load_tags(game).items():
        old = [dict(e) for e in entries if e.get("preset") != "3x3"]
        if old:
            out[pk] = old
    return out


class TestReadersHideOldEntries(unittest.TestCase):
    def setUp(self):
        self.game, self.ctrl, self.gm = _env()

    def test_getter_returns_only_3x3(self):
        tags = self.ctrl.get_tags_for_game(self.game)
        self.assertEqual(sorted(tags), ["0", "0.0.0"])
        self.assertTrue(all(e["preset"] == "3x3" for es in tags.values() for e in es))

    def test_active_game_getter_and_moves_list_icon_source(self):
        self.gm.active_game = self.game
        self.ctrl._load_into_cache(self.game)
        self.assertEqual(sorted(self.ctrl.get_tags_for_current_game()), ["0", "0.0.0"])
        self.assertNotIn("0.0", self.ctrl.get_tags_for_current_game())  # no icon for the CCT-only move

    def test_log_column_flag_is_3x3_only(self):
        from app.models.database_model import GameData
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        only_old = GameData(game_number=2, pgn=_PGN)
        S.store_tags(only_old, {"0": [S.make_entry("CLAMP", "C", "x"), S.make_entry("CCT", "Threats", "y")]}, {})
        self.assertFalse(only_old.has_chess_log_tags)
        self.assertTrue(self.game.has_chess_log_tags)

    def test_check_logs_notes_exclude_old_entries(self):
        from app.services.chess_log_shallow_service import build_notes
        three, _ign = build_notes([self.game], self.ctrl.get_tags_for_game)
        sent = " ".join(" ".join(n[4:]) for n in three)
        self.assertNotIn("old clamp note", sent)
        self.assertNotIn("old cct note", sent)
        self.assertEqual([n[2] for n in three], ["0", "0.0.0"])

    def test_narrative_prompt_excludes_old_entries(self):
        from app.config.config_loader import ConfigLoader
        from app.services.chess_log_narrative_service import build_prompt
        prompt = build_prompt([self.game], player="Alice", config=ConfigLoader().load(),
                              get_tags_for_game=self.ctrl.get_tags_for_game)
        self.assertIn("kept 3x3 answer", prompt)
        for text in ("old clamp note", "old cct note", "CLAMP", "CCT"):
            self.assertNotIn(text, prompt)

    def test_counts_and_player_list_ignore_old_entries(self):
        from app.services.chess_log_stats_service import compute_narrative_counts, get_all_players
        self.assertEqual(
            compute_narrative_counts([self.game], "Alice", "both", self.ctrl.get_tags_for_game), (1, 1, 2, 0))
        self.assertEqual(get_all_players([self.game], get_tags_for_game=self.ctrl.get_tags_for_game), [])

    def test_exported_rows_exclude_old_entries(self):
        from app.views.dialogs.logged_moments import build_logged_moment_groups
        groups = build_logged_moment_groups([self.game], self.ctrl)
        rows = groups[0]["rows"]
        self.assertEqual([r.preset for r in rows], ["3x3", "3x3"])
        texts = " ".join(e["why"] for r in rows for e in r.entries)
        self.assertNotIn("old", texts)

    @requires_qt
    def test_show_logged_moments_dialog_rows(self):
        from PyQt6.QtWidgets import QApplication
        from app.views.dialogs.show_tags_dialog import ShowTagsDialog
        QApplication.instance() or QApplication(sys.argv[:1])
        dlg = ShowTagsDialog({}, self.game, self.ctrl)
        self.assertEqual([r[0] for r in dlg._rows_data], ["0", "0.0.0"])

    def test_three_moment_warning_does_not_count_old_moments(self):
        self.gm.active_game = self.game
        self.ctrl._load_into_cache(self.game)
        self.gm.get_active_path.return_value = (0, 0, 0, 0)
        with patch("app.controllers.chess_log_controller.encode_path", return_value="0.0.0.0"), \
                patch.object(self.ctrl, "_confirm_extra_moment") as nag:
            self.assertTrue(self.ctrl.should_confirm_extra_moment())
        nag.assert_not_called()   # 2 stored legacy-bearing paths + 2 3x3 paths, but only 2 moments


class TestWritersKeepOldEntries(unittest.TestCase):
    def setUp(self):
        self.game, self.ctrl, self.gm = _env()
        self.before = legacy_in_pgn(self.game)
        self.assertEqual(sorted(self.before), ["0", "0.0"])

    def _assert_kept(self):
        self.assertEqual(legacy_in_pgn(self.game), self.before)

    def test_logging_on_the_same_move(self):
        self.gm.active_game = self.game
        self.ctrl._load_into_cache(self.game)
        with patch("app.controllers.chess_log_controller.encode_path", return_value="0"):
            self.assertTrue(self.ctrl.add_moment_at_active_path(
                [{"preset": "3x3", "cat": "Why2", "why": "new answer"}]))
        self._assert_kept()
        self.assertEqual([e["cat"] for e in self.ctrl.get_tags_for_game(self.game)["0"]], ["Why2"])

    def test_logging_on_a_move_that_only_has_an_old_moment(self):
        self.gm.active_game = self.game
        self.ctrl._load_into_cache(self.game)
        with patch("app.controllers.chess_log_controller.encode_path", return_value="0.0"):
            self.assertTrue(self.ctrl.add_moment_at_active_path(
                [{"preset": "3x3", "cat": "Why1", "why": "on the cct move"}]))
        self._assert_kept()

    @requires_qt
    def test_save_in_show_logged_moments_after_editing(self):
        from PyQt6.QtWidgets import QApplication
        from app.views.dialogs.show_tags_dialog import ShowTagsDialog
        QApplication.instance() or QApplication(sys.argv[:1])
        dlg = ShowTagsDialog({}, self.game, self.ctrl)
        dlg._row_widgets[0]._why_texts["Why1"].setPlainText("edited answer")
        dlg._on_save()
        self._assert_kept()
        self.assertEqual(self.ctrl.get_tags_for_game(self.game)["0"][0]["why"], "edited answer")

    @requires_qt
    def test_save_in_show_logged_moments_after_emptying_a_moment(self):
        from PyQt6.QtWidgets import QApplication
        from app.views.dialogs.show_tags_dialog import ShowTagsDialog
        QApplication.instance() or QApplication(sys.argv[:1])
        dlg = ShowTagsDialog({}, self.game, self.ctrl)
        for te in dlg._row_widgets[0]._why_texts.values():
            te.setPlainText("")
        dlg._on_save()
        self._assert_kept()
        self.assertNotIn("0", self.ctrl.get_tags_for_game(self.game))   # the 3x3 moment is gone
        self.assertIn("0", legacy_in_pgn(self.game))                    # the old entry is not

    def test_check_logs_run_records_without_touching_old_entries(self):
        from app.controllers.chess_log_tab_controller import ChessLogTabController
        tab = ChessLogTabController(config={}, database_controller=MagicMock())
        tab.set_chess_log_controller(self.ctrl)
        tab._resolve_games = lambda: [self.game]
        key = (self.game, "0", "3x3", "Why1")
        classified = frozenset((self.game, pk, "3x3", c) for pk in ("0", "0.0.0") for c in ("Why1", "Why2", "Why3", "Why4"))
        self.assertIsNone(tab._record_check_run(frozenset({key}), frozenset(), classified, "m", "2026-11-07T10:00:00Z"))
        self._assert_kept()
        stored = {e["cat"]: e for e in self.ctrl.get_tags_for_game(self.game)["0"]}
        self.assertTrue(stored["Why1"]["is_shallow"])

    @requires_qt
    def test_save_in_check_logs_dialog_after_editing(self):
        from PyQt6.QtWidgets import QApplication
        from app.views.dialogs.show_shallow_tags_dialog import ShowShallowTagsDialog
        QApplication.instance() or QApplication(sys.argv[:1])
        key = frozenset({(self.game, "0", "3x3", "Why1")})
        dlg = ShowShallowTagsDialog(
            config={}, games=[self.game], controller=self.ctrl,
            shallow_keys=key, vague_keys=frozenset(), classified_keys=frozenset(), saved_mode=True)
        dlg._row_widgets[0]._why_texts["Why1"].setPlainText("rewritten")
        dlg._on_save()
        self._assert_kept()

    def test_clear_removes_everything(self):
        self.gm.active_game = self.game
        self.ctrl._load_into_cache(self.game)
        self.assertTrue(self.ctrl.clear_tags_for_current_game())
        self.assertEqual(legacy_in_pgn(self.game), {})
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        self.assertEqual(S.load_tags(self.game), {})


class TestGameSetChangeCoversEverySource(unittest.TestCase):
    """#77: stored results clear when the game set changes; every Data Source."""

    def _ctrl(self, source):
        from app.controllers.chess_log_tab_controller import ChessLogTabController
        c = ChessLogTabController(config={}, database_controller=MagicMock())
        c._start_dropdown_worker = MagicMock()
        c._source_selection = source
        c._player_explicit_selected = True
        c._current_player = "Alice"
        return c

    def test_each_source_clears_on_a_different_set_and_keeps_on_the_same(self):
        from app.models.database_model import GameData
        for source in (1, 2, 3, 4):
            with self.subTest(source=source):
                c = self._ctrl(source)
                a, b = [GameData(game_number=1)], [GameData(game_number=1)]
                c._check_game_set_changed(games=a)
                c._cached_narrative = "kept"
                c._check_game_set_changed(games=a)
                self.assertEqual(c._cached_narrative, "kept")
                c._check_game_set_changed(games=b)
                self.assertEqual(c._cached_narrative, "")

    def test_selected_games_sources_resolve_through_the_callback_and_clear_on_new_selection(self):
        from app.models.database_model import GameData
        g1, g2 = GameData(game_number=1), GameData(game_number=2)
        selection = [g1]
        for source in (3, 4):
            with self.subTest(source=source):
                c = self._ctrl(source)
                c.set_get_selected_games_callback(lambda active_only: list(selection))
                c._check_game_set_changed()
                c._cached_narrative = "kept"
                c.notify_selection_changed()          # same selection: kept
                c._check_game_set_changed()
                self.assertEqual(c._cached_narrative, "kept")
                selection[:] = [g2]
                c._check_game_set_changed()
                self.assertEqual(c._cached_narrative, "")
                selection[:] = [g1]

    def test_source_change_clears_results(self):
        c = self._ctrl(1)
        c._cached_narrative = "x"
        c.set_source_selection(2)
        self.assertEqual(c._cached_narrative, "")

    def test_active_database_switch_clears_results_for_the_database_sources(self):
        for source in (1, 2):
            with self.subTest(source=source):
                c = self._ctrl(source)
                c._resolve_games = lambda: []
                c._cached_narrative = "x"
                c._cached_shallow_keys = frozenset({("g", "0", "3x3", "Why1")})
                c._on_active_database_changed(MagicMock())
                self.assertEqual(c._cached_narrative, "")
                self.assertEqual(c._cached_shallow_keys, frozenset())
                self.assertEqual(c._current_player, "")
                self.assertFalse(c._player_explicit_selected)

    def test_active_database_switch_leaves_selected_games_sources_to_the_selection(self):
        """Sources 3 and 4 follow the selection, not the active database (see the test above)."""
        for source in (3, 4):
            with self.subTest(source=source):
                c = self._ctrl(source)
                c._cached_narrative = "x"
                c._on_active_database_changed(MagicMock())
                self.assertEqual(c._cached_narrative, "x")


if __name__ == "__main__":
    unittest.main()

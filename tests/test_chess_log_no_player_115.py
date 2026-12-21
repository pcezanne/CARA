"""#115: the Chess Log tab has no player; every logged moment in the chosen data counts.

Invented data only.
"""

from __future__ import annotations

import inspect
import sys
import unittest
from unittest.mock import MagicMock, patch

try:
    from PyQt6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication(sys.argv)
    _QT = True
except Exception:  # pragma: no cover
    _QT = False

requires_qt = unittest.skipUnless(_QT, "Qt not available")

if _QT:
    from app.config.config_loader import ConfigLoader
    from app.controllers.chess_log_tab_controller import ChessLogTabController
    from app.models.database_model import GameData
    from app.services.chess_log_narrative_service import build_prompt
    from app.services.chess_log_stats_service import compute_narrative_counts
    from app.services.chess_log_storage_service import ChessLogStorageService as S
    from tests.chess_log_tab_helper import StorageBackedChessLogController
    from tests.test_chess_log_exports_91 import _Harness
    from tests.test_chess_log_exports_91 import _entry as _flagged_entry
    from tests.test_chess_log_exports_91 import _game as _game_with_tags

_CONFIG = None


def _config():
    global _CONFIG
    if _CONFIG is None:
        _CONFIG = ConfigLoader().load()
    return _CONFIG


def _make_game(white, black, date="2026.03.01", tags=None, notes=""):
    from app.services.notes_storage_service import NotesStorageService
    pgn = (
        f'[Event "Test"]\n[Site "?"]\n[Date "{date}"]\n[Round "?"]\n'
        f'[White "{white}"]\n[Black "{black}"]\n[Result "1-0"]\n\n1. e4 e5 2. Nf3 Nc6 *\n'
    )
    game = GameData(game_number=1, pgn=pgn, white=white, black=black, date=date, result="1-0")
    if tags:
        S.store_tags(game, tags)
    if notes:
        NotesStorageService.store_notes(game, notes)
    return game


def _e(cat="Why1", why="a reason"):
    return S.make_entry("3x3", cat, why)


@requires_qt
class TestNarrativeIncludesEveryGame(unittest.TestCase):

    def _prompt(self, games):
        return build_prompt(games, config=_config(), get_tags_for_game=S.load_resolved_paths)

    def test_games_with_different_player_names_are_all_included(self):
        games = [
            _make_game("Alice Example", "Bob Example", "2026.03.01", {"0": [_e(why="first game note")]}),
            _make_game("Carol Example", "alice_online", "2026.03.08", {"0.0": [_e(why="second game note")]}),
            _make_game("Dana Example", "Erin Example", "2026.03.15", {"0": [_e(why="third game note")]}),
        ]
        prompt = self._prompt(games)
        for text in ("first game note", "second game note", "third game note"):
            self.assertIn(text, prompt)
        self.assertIn("3 games, from March 1, 2026 to March 15, 2026", prompt)

    def test_header_has_no_you_marker_exact(self):
        game = _make_game("Alice", "Bob", "2026.08.24", {"0": [_e()]})
        self.assertIn("### August 24, 2026: Alice (White) vs Bob (Black), 1-0", self._prompt([game]))
        self.assertNotIn(", you", self._prompt([game]))

    def test_both_sides_of_one_game_are_included(self):
        game = _make_game("Alice", "Bob", tags={"0": [_e(why="white side")], "0.0": [_e(why="black side")]})
        prompt = self._prompt([game])
        self.assertIn("white side", prompt)
        self.assertIn("black side", prompt)

    def test_note_only_game_still_follows_the_existing_rules(self):
        noted = _make_game("Alice", "Bob", "2026.03.22", notes="Lost on time in a drawn endgame.")
        empty = _make_game("Dana", "Erin", "2026.03.29")
        prompt = self._prompt([noted, empty])
        self.assertIn("Whole-game note:\nLost on time in a drawn endgame.", prompt)
        self.assertIn("(no logged moments)", prompt)
        self.assertNotIn("Dana", prompt)       # neither a note nor a moment: left out
        self.assertIn("1 game,", prompt)


@requires_qt
class TestStatsCountEveryMoment(unittest.TestCase):

    def test_counts_cover_every_game_and_side(self):
        games = [
            _make_game("Alice Example", "Bob Example", tags={"0": [_e()], "0.0": [_e()]}),
            _make_game("Carol Example", "alice_online", tags={"0.0": [_e()]}),
            _make_game("Dana Example", "Erin Example"),
        ]
        self.assertEqual(compute_narrative_counts(games, S.load_resolved_paths), (3, 2, 3, 0))

    def test_flagged_moments_are_counted_in_every_game(self):
        flagged = S.make_entry("3x3", "Why1", "x", is_shallow=True)
        games = [
            _make_game("A", "B", tags={"0": [flagged]}),
            _make_game("C", "D", tags={"0.0": [flagged]}),
        ]
        self.assertEqual(compute_narrative_counts(games, S.load_resolved_paths), (2, 2, 2, 2))


@requires_qt
class TestTabControllerHasNoPlayer(unittest.TestCase):

    def test_removed_names_are_gone(self):
        ctrl = ChessLogTabController(config={}, database_controller=MagicMock())
        for name in (
            "_current_player", "_player_explicit_selected", "_last_players", "_color_filter",
            "_dropdown_worker", "has_player_selected", "get_last_players", "get_player_display_name",
            "set_player_selection", "clear_player_selection", "set_color_filter",
            "_refresh_players_and_game_set", "_start_dropdown_worker", "_on_players_ready",
            "players_ready", "player_selection_cleared",
        ):
            self.assertFalse(hasattr(ctrl, name), name)
        import app.controllers.chess_log_tab_controller as mod
        self.assertFalse(hasattr(mod, "ChessLogPlayerDropdownWorker"))

    def test_removed_modules_are_gone(self):
        for name in ("app.utils.player_matcher", "app.utils.chess_log_color_scoping"):
            with self.assertRaises(ImportError):
                __import__(name)

    def test_narrative_and_counts_take_no_player(self):
        from app.services.chess_log_narrative_service import generate_narrative
        for fn in (build_prompt, generate_narrative, compute_narrative_counts):
            params = inspect.signature(fn).parameters
            self.assertNotIn("player", params, fn.__name__)
            self.assertNotIn("color_filter", params, fn.__name__)

    def test_check_log_moments_come_from_every_game_in_scope(self):
        g1 = _game_with_tags({"0": [_flagged_entry("3x3", "Why1", "one", is_shallow=True)]}, "Alice Example", "Bob Example")
        g2 = _game_with_tags({"0.0": [_flagged_entry("3x3", "Why1", "two", is_shallow=True)]}, "Carol Example", "alice_online")
        g3 = _game_with_tags({"0": [_flagged_entry("3x3", "Why1", "three")]}, "Dana Example", "Erin Example")  # not flagged
        h = _Harness([g1, g2, g3])
        try:
            moments = h.ctrl.get_check_log_moments()
            self.assertEqual([(m.game, m.path_key) for m in moments], [(g1, "0"), (g2, "0.0")])
        finally:
            h.close()

    def test_narrative_with_no_moments_says_so(self):
        game = _make_game("Alice", "Bob")
        ctrl = ChessLogTabController(config={}, database_controller=MagicMock())
        ctrl.set_chess_log_controller(StorageBackedChessLogController())
        ctrl._source_selection = 1
        ctrl._resolve_games = MagicMock(return_value=[game])
        failed = []
        ctrl.narrative_failed.connect(failed.append)
        with patch("app.controllers.chess_log_tab_controller.resolve_default_provider",
                   return_value=("openai", "m", "k", None)):
            ctrl.request_narrative()
        self.assertEqual(failed, ["No logged moments to summarize."])
        self.assertIsNone(ctrl._narrative_thread)

    def test_source_and_database_changes_invalidate_results(self):
        ctrl = ChessLogTabController(config={}, database_controller=MagicMock())
        ctrl.set_chess_log_controller(StorageBackedChessLogController())
        ctrl._resolve_games = MagicMock(return_value=[])
        fired = []
        ctrl.results_invalidated.connect(lambda: fired.append(1))
        ctrl.set_source_selection(2)
        self.assertEqual(len(fired), 1)
        ctrl._on_active_database_changed(None)
        self.assertEqual(len(fired), 2)


@requires_qt
class TestHasLoggedMoments(unittest.TestCase):

    def _ctrl(self, games):
        ctrl = ChessLogTabController(config={}, database_controller=MagicMock())
        ctrl.set_chess_log_controller(StorageBackedChessLogController())
        ctrl._source_selection = 1
        ctrl._games = games
        ctrl._resolve_games = lambda: ctrl._games
        return ctrl

    def test_false_for_an_empty_source(self):
        self.assertFalse(self._ctrl([]).has_logged_moments())

    def test_false_for_games_without_moments(self):
        self.assertFalse(self._ctrl([_make_game("A", "B")]).has_logged_moments())

    def test_true_once_a_game_has_a_moment(self):
        self.assertTrue(self._ctrl([_make_game("A", "B", tags={"0": [_e()]})]).has_logged_moments())

    def test_false_without_a_chess_log_controller(self):
        ctrl = ChessLogTabController(config={}, database_controller=MagicMock())
        self.assertFalse(ctrl.has_logged_moments())

    def test_signal_fires_on_a_change_and_not_otherwise(self):
        ctrl = self._ctrl([])
        seen = []
        ctrl.logged_moments_changed.connect(seen.append)
        ctrl._refresh_logged_moments_state()          # first answer: False
        ctrl._refresh_logged_moments_state()          # unchanged
        self.assertEqual(seen, [False])
        ctrl._games = [_make_game("A", "B", tags={"0": [_e()]})]
        ctrl._refresh_logged_moments_state()          # now True
        ctrl._refresh_logged_moments_state()          # unchanged
        self.assertEqual(seen, [False, True])
        ctrl._games = []
        ctrl._refresh_logged_moments_state()          # back to False
        self.assertEqual(seen, [False, True, False])

    def test_a_new_data_source_always_announces(self):
        ctrl = self._ctrl([])
        seen = []
        ctrl.logged_moments_changed.connect(seen.append)
        ctrl.set_source_selection(1)
        ctrl.set_source_selection(2)
        self.assertEqual(seen, [False, False])

    def test_view_placeholder_follows_the_signal(self):
        from app.views.detail_chess_log_tab_view import DetailChessLogTabView
        ctrl = self._ctrl([])
        view = DetailChessLogTabView({})
        view.set_controller(ctrl)
        view._source_combo.blockSignals(True)
        view._source_combo.setCurrentIndex(1)
        view._source_combo.blockSignals(False)
        ctrl._refresh_logged_moments_state(force=True)
        self.assertFalse(view._placeholder.isHidden())
        self.assertEqual(view._placeholder.text(), "No logged moments in this data.")
        ctrl._games = [_make_game("A", "B", tags={"0": [_e()]})]
        ctrl._refresh_logged_moments_state()
        self.assertTrue(view._placeholder.isHidden())


@requires_qt
class TestViewHasNoPlayerControl(unittest.TestCase):

    def test_no_player_combo_or_label(self):
        from PyQt6.QtWidgets import QComboBox, QLabel
        from app.views.detail_chess_log_tab_view import DetailChessLogTabView
        view = DetailChessLogTabView({})
        self.assertFalse(hasattr(view, "_player_combo"))
        selector = view._content_layout.itemAt(0).widget()
        self.assertEqual([w.text() for w in selector.findChildren(QLabel)], ["Data Source:"])
        self.assertEqual(len(selector.findChildren(QComboBox)), 1)

    def test_placeholder_text_is_exact(self):
        from app.views.detail_chess_log_tab_view import DetailChessLogTabView
        view = DetailChessLogTabView({})
        view._source_combo.blockSignals(True)
        view._source_combo.setCurrentIndex(2)
        view._source_combo.blockSignals(False)
        view._on_logged_moments_changed(False)
        self.assertEqual(view._placeholder.text(), "No logged moments in this data.")

    def test_check_logs_needs_only_ai_and_a_source(self):
        from app.views.detail_chess_log_tab_view import DetailChessLogTabView
        view = DetailChessLogTabView({})
        ctrl = MagicMock()
        ctrl.is_ai_configured.return_value = True
        ctrl.get_available_models.return_value = ["m"]
        ctrl.get_default_narrative_model.return_value = "m"
        ctrl.get_narrative_timeout_seconds.return_value = 60
        ctrl.get_narrative_token_limit.return_value = 12000
        ctrl.get_narrative_model_override.return_value = None
        ctrl.get_source_selection.return_value = 0
        ctrl.has_logged_moments.return_value = True
        ctrl.get_last_narrative_result.return_value = ("", [], None)
        ctrl.get_last_shallow_result.return_value = (frozenset(), frozenset(), None)
        view._controller = ctrl
        view._source_combo.blockSignals(True)
        view._source_combo.setCurrentIndex(1)
        view._source_combo.blockSignals(False)
        view._refresh_ai_state()
        self.assertTrue(view._show_shallow_btn.isEnabled())


@requires_qt
class TestReportsTakeNoPlayer(unittest.TestCase):

    def test_pdf_and_html_signatures_have_no_player(self):
        from app.services.chess_log_html_service import ChessLogHTMLService
        from app.services.chess_log_pdf_service import ChessLogPDFService
        for fn in (ChessLogPDFService.export_report, ChessLogPDFService.export_narrative_report,
                   ChessLogHTMLService.narrative_html, ChessLogHTMLService.report_html):
            self.assertNotIn("player_name", inspect.signature(fn).parameters, fn.__name__)

    def test_html_report_and_narrative_titles(self):
        from app.services.chess_log_html_service import ChessLogHTMLService
        svc = ChessLogHTMLService({})
        report = svc.report_html("Active Database", "", [])
        self.assertIn("<strong>Chess Log</strong></h2>", report)
        self.assertNotIn("Player:", report)
        narrative = svc.narrative_html("Active Database", "Body.")
        self.assertIn("Narrative Summary", narrative)
        self.assertNotIn("Player:", narrative)


if __name__ == "__main__":
    unittest.main()

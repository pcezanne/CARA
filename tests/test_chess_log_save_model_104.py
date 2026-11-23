"""#104: one save step.  Log/Clear write into the game at once; a Check Logs run records its own results.

Real ChessLogController, real ChessLogChartsController and real PGN round-trips on invented
games; the AI is never called, and only the database controller is a mock.  The golden file
``fixtures/chess_log_check_record_golden_104.json`` is what the pre-#104 Check Logs dialog's Save
with no edits wrote for the same invented data (captured before that path was removed).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO))

from tests.chess_log_check_record_helper import MAINLINE_PGN, RUN_INFO, SCENARIOS, Env  # noqa: E402


def _qt_starts_cleanly() -> bool:
    probe = (
        "import os; os.environ.setdefault('QT_QPA_PLATFORM','offscreen'); "
        "from PyQt6.QtWidgets import QApplication; a = QApplication([]); print('ok')"
    )
    try:
        r = subprocess.run([sys.executable, "-c", probe], capture_output=True, timeout=10, cwd=str(_REPO))
        return r.returncode == 0 and b"ok" in r.stdout
    except Exception:
        return False


_QT_OK = _qt_starts_cleanly()
requires_qt = unittest.skipUnless(_QT_OK, "Qt platform plugin unavailable")

if _QT_OK:
    from PyQt6.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication(sys.argv[:1])

_GOLDEN = json.loads((_REPO / "tests" / "fixtures" / "chess_log_check_record_golden_104.json").read_text())
_STORE = "app.controllers.chess_log_controller.ChessLogStorageService.store_tags"


def _charts(env):
    from app.controllers.chess_log_charts_controller import ChessLogChartsController
    charts = ChessLogChartsController(config={}, database_controller=env.dc)
    charts.set_chess_log_controller(env.clc)
    charts._resolve_games = lambda: list(env.games)
    return charts


def _record(env, charts):
    shallow, vague, classified = env.run_result()
    return charts._record_check_run(shallow, vague, classified, RUN_INFO["model"], RUN_INFO["date"])


# ---------------------------------------------------------------------------
# Check Logs: the run records what today's Save with no edits wrote
# ---------------------------------------------------------------------------

@requires_qt
class TestRunRecordsWhatSaveWithNoEditsWrote(unittest.TestCase):
    def test_golden_file_covers_changes(self):
        for name in SCENARIOS:
            self.assertNotEqual(_GOLDEN[name]["before"], _GOLDEN[name]["after"], name)

    def test_starting_state_matches_golden(self):
        for name in SCENARIOS:
            self.assertEqual(Env(name).snapshot(), _GOLDEN[name]["before"], name)

    def test_run_alone_records_exactly_the_golden_output(self):
        for name in ("live_full", "live_partial"):
            with self.subTest(name):
                env = Env(name)
                self.assertIsNone(_record(env, _charts(env)))
                self.assertEqual(env.snapshot(), _GOLDEN[name]["after"])
                env.dc.mark_database_unsaved.assert_called_with(env.db_model)

    def test_run_plus_no_edit_dialog_save_is_the_golden_output(self):
        for name in ("live_full", "live_partial"):
            with self.subTest(name):
                env = Env(name)
                _record(env, _charts(env))
                env.dc.mark_database_unsaved.reset_mock()
                dlg = env.open_dialog()
                dlg._on_save()
                self.assertEqual(env.snapshot(), _GOLDEN[name]["after"])
                env.dc.mark_database_unsaved.assert_not_called()  # nothing left for Save to write

    def test_saved_mode_save_with_no_edits_still_writes_the_same_repairs(self):
        env = Env("saved")
        env.open_dialog()._on_save()
        self.assertEqual(env.snapshot(), _GOLDEN["saved"]["after"])
        env.dc.mark_database_unsaved.assert_called_with(env.db_model)

    def test_partial_run_leaves_unparsed_answers_untouched(self):
        env = Env("live_partial")
        _record(env, _charts(env))
        snap = env.snapshot()
        self.assertNotIn("check_hash", snap[0]["tags"]["0.0.0"][0])      # unparsed CLAMP note
        self.assertIsNone(snap[2]["check_run"])                        # unparsed 3x3 game
        self.assertNotIn("check_hash", snap[2]["tags"]["0"][0])

    def test_run_with_nothing_classified_records_nothing(self):
        env = Env("live_full")
        charts = _charts(env)
        with patch.object(env.clc, "save_games") as save:
            self.assertIsNone(charts._record_check_run(frozenset(), frozenset(), frozenset(), "m", "t"))
        save.assert_not_called()
        self.assertEqual(env.snapshot(), _GOLDEN["live_full"]["before"])

    def test_rows_recorded_are_the_rows_the_dialog_shows(self):
        from app.services.chess_log_check_record_service import build_row_decisions
        for name in ("live_full", "live_partial", "saved"):
            with self.subTest(name):
                env = Env(name)
                shallow, vague, _ = env.run_result()
                dlg = env.open_dialog()
                shown = [(env.games.index(g), pk, pr) for (pk, pr, _e), g in zip(dlg._rows, dlg._row_games)]
                built = [(env.games.index(r.game), r.path_key, r.preset)
                         for r in build_row_decisions(env.clc, env.games, shallow, vague)]
                self.assertEqual(sorted(shown), sorted(built))
                self.assertTrue(shown)

    def test_results_are_recorded_before_the_dialog_is_told(self):
        env = Env("live_full")
        charts = _charts(env)
        seen = []
        charts.shallow_ready.connect(lambda *a: seen.append(env.snapshot()))
        shallow, vague, classified = env.run_result()
        charts._finish_shallow_run(shallow, vague, classified, None, RUN_INFO["model"])
        self.assertEqual(len(seen), 1)
        after = _GOLDEN["live_full"]["after"]
        self.assertEqual([s["tags"] for s in seen[0]], [a["tags"] for a in after])
        self.assertEqual(seen[0][0]["check_run"]["model"], RUN_INFO["model"])


# ---------------------------------------------------------------------------
# Check Logs dialog: Save writes only the user's edits; Cancel discards only those
# ---------------------------------------------------------------------------

@requires_qt
class TestDialogSaveAndCancelAreEditsOnly(unittest.TestCase):
    def _edited_dialog(self):
        env = Env("live_full")
        _record(env, _charts(env))
        recorded = env.snapshot()
        env.dc.mark_database_unsaved.reset_mock()
        dlg = env.open_dialog()
        i = next(i for i, (pk, pr, _e) in enumerate(dlg._rows) if pk == "0" and pr == "CLAMP")
        original = dlg._pending_entries

        def edited(row, _orig=original, _i=i):
            entries = _orig(row)
            if row == _i:
                entries = [{**e, "why": "I blundered a piece", "is_shallow": False} for e in entries]
            return entries
        dlg._pending_entries = edited
        return env, dlg, recorded

    def test_cancel_discards_the_edit_and_keeps_the_recorded_verdicts(self):
        env, dlg, recorded = self._edited_dialog()
        dlg.reject()
        self.assertEqual(env.snapshot(), recorded)
        env.dc.mark_database_unsaved.assert_not_called()
        self.assertTrue(recorded[0]["tags"]["0"][0]["is_shallow"])

    def test_save_writes_the_edit_and_nothing_else(self):
        env, dlg, recorded = self._edited_dialog()
        dlg._on_save()
        after = env.snapshot()
        self.assertEqual(after[0]["tags"]["0"][0]["why"], "I blundered a piece")
        self.assertNotIn("is_shallow", after[0]["tags"]["0"][0])
        self.assertEqual(after[0]["tags"]["0.0"], recorded[0]["tags"]["0.0"])
        self.assertEqual(after[1:], recorded[1:])
        self.assertEqual(after[0]["check_run"], recorded[0]["check_run"])
        env.dc.mark_database_unsaved.assert_called_with(env.db_model)


@requires_qt
class TestNormalModeSaveAfterAutomaticRecording(unittest.TestCase):
    """The dialog's Save/Cancel in normal mode (the run is already recorded), with real row widgets."""

    def _open(self):
        env = Env("live_full")
        _record(env, _charts(env))
        recorded = env.snapshot()
        env.dc.mark_database_unsaved.reset_mock()
        dlg = env.open_dialog()
        i = next(i for i, (pk, pr, _e) in enumerate(dlg._rows) if pk == "0" and pr == "CLAMP")
        return env, dlg, dlg._widget_for_row[i], recorded

    def test_editing_an_answer_drops_its_chip_and_keeps_its_old_check_hash(self):
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        env, dlg, widget, recorded = self._open()
        old_hash = recorded[0]["tags"]["0"][0]["check_hash"]
        widget._why_texts["why"].setPlainText("I blundered a piece")
        dlg._on_save()
        entry = env.snapshot()[0]["tags"]["0"][0]
        self.assertEqual(entry["why"], "I blundered a piece")
        self.assertNotIn("is_shallow", entry)
        self.assertEqual(entry["check_hash"], old_hash)               # not cleared, not re-stamped
        self.assertNotEqual(old_hash, S.compute_check_hash("I blundered a piece"))
        self.assertGreaterEqual(env.clc.count_unchecked_answers(env.games), 1)   # new text counts as unchecked
        self.assertEqual(env.snapshot()[1:], recorded[1:])

    def test_restoring_the_original_text_keeps_the_chip_and_stays_checked(self):
        env, dlg, widget, recorded = self._open()
        widget._why_texts["why"].setPlainText("changed")
        widget._why_texts["why"].setPlainText("I blundered")
        dlg._on_save()
        self.assertEqual(env.snapshot(), recorded)

    def test_ignore_toggle_is_written(self):
        env, dlg, widget, recorded = self._open()
        widget._ignore_check.setChecked(True)
        dlg._on_save()
        entry = env.snapshot()[0]["tags"]["0"][0]
        self.assertTrue(entry["ignore_shallow"])
        import hashlib
        self.assertEqual(entry["ignore_text_hash"], hashlib.sha256(b"I blundered").hexdigest())
        self.assertEqual(entry["check_hash"], recorded[0]["tags"]["0"][0]["check_hash"])
        self.assertEqual(env.snapshot()[1:], recorded[1:])
        env.dc.mark_database_unsaved.assert_called_with(env.db_model)

    def test_save_with_no_edits_writes_nothing_and_does_not_mark_unsaved(self):
        env, dlg, _w, recorded = self._open()
        dlg._on_save()
        self.assertEqual(env.snapshot(), recorded)
        env.dc.mark_database_unsaved.assert_not_called()

    def test_cancel_asks_nothing_in_normal_mode(self):
        env, dlg, widget, recorded = self._open()
        widget._why_texts["why"].setPlainText("edit")
        with patch("app.views.dialogs.show_shallow_tags_dialog.ConfirmationDialog.show_confirmation") as ask:
            dlg.reject()
        ask.assert_not_called()
        self.assertEqual(env.snapshot(), recorded)


@requires_qt
class TestCancelInRetryMode(unittest.TestCase):
    """Cancel is the last chance to keep a run's results when recording failed: it asks first."""

    def _failed_run_dialog(self):
        env = Env("live_full")
        charts = _charts(env)
        with patch(_STORE, return_value=False):
            _record(env, charts)
        self.assertEqual(env.snapshot(), _GOLDEN["live_full"]["before"])
        return env, env.open_dialog(record_pending=True)

    def test_cancel_asks_and_no_keeps_the_dialog_and_save_still_records(self):
        env, dlg = self._failed_run_dialog()
        dlg.show()
        with patch("app.views.dialogs.show_shallow_tags_dialog.ConfirmationDialog.show_confirmation",
                   return_value=False) as ask:
            dlg._cancel_btn.click()
            dlg.close()                       # the window close button and Esc go through reject() too
        self.assertEqual(ask.call_count, 2)
        self.assertIn("haven't been recorded", ask.call_args[0][2])
        self.assertTrue(dlg.isVisible())
        self.assertEqual(env.snapshot(), _GOLDEN["live_full"]["before"])
        dlg._on_save()
        self.assertEqual(env.snapshot(), _GOLDEN["live_full"]["after"])

    def test_cancel_then_yes_discards(self):
        from PyQt6.QtWidgets import QDialog
        env, dlg = self._failed_run_dialog()
        with patch("app.views.dialogs.show_shallow_tags_dialog.ConfirmationDialog.show_confirmation",
                   return_value=True) as ask:
            dlg.reject()
        ask.assert_called_once()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(env.snapshot(), _GOLDEN["live_full"]["before"])


# ---------------------------------------------------------------------------
# A run that cannot be recorded
# ---------------------------------------------------------------------------

@requires_qt
class TestRecordingFailure(unittest.TestCase):
    def test_failed_write_restores_games_and_reports(self):
        env = Env("live_full")
        charts = _charts(env)
        with patch(_STORE, return_value=False):
            error = _record(env, charts)
        self.assertIn("could not be recorded", error)
        self.assertEqual(env.snapshot(), _GOLDEN["live_full"]["before"])
        # Nothing is left staged in memory either.
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        for g in env.games:
            self.assertEqual(env.clc.get_tags_for_game(g), S.load_tags(g))

    def test_exception_during_recording_is_reported_not_raised(self):
        env = Env("live_full")
        charts = _charts(env)
        with patch.object(env.clc, "save_games", side_effect=RuntimeError("boom")):
            self.assertIn("could not be recorded", _record(env, charts))

    def test_results_dialog_still_opens_and_says_so_and_save_records_again(self):
        env = Env("live_full")
        charts = _charts(env)
        order = []
        charts.check_record_failed.connect(lambda msg, follows: order.append(("failed", follows, msg)))
        charts.shallow_ready.connect(lambda *a: order.append(("ready",)))
        shallow, vague, classified = env.run_result()
        with patch(_STORE, return_value=False):
            charts._finish_shallow_run(shallow, vague, classified, None, RUN_INFO["model"])
        self.assertEqual([o[0] for o in order], ["failed", "ready"])
        self.assertTrue(order[0][1])

        from app.views.detail_chess_log_charts_view import DetailChessLogChartsView
        view = DetailChessLogChartsView({})
        ctl = MagicMock()
        ctl.resolve_games.return_value = env.games
        ctl.get_chess_log_controller.return_value = env.clc
        ctl.get_cached_shallow_model_label.return_value = RUN_INFO["model"]
        ctl.get_cached_shallow_timestamp.return_value = RUN_INFO["date"]
        ctl.get_narrative_model_override.return_value = ""
        ctl.get_default_narrative_model.return_value = ""
        view._controller = ctl
        view._on_check_record_failed(order[0][2], True)
        with patch("app.views.dialogs.show_shallow_tags_dialog.ShowShallowTagsDialog") as dialog_cls:
            view._on_shallow_ready(shallow, vague, classified, None)
        kwargs = dialog_cls.call_args.kwargs
        self.assertTrue(kwargs["record_pending"])
        self.assertIn("could not be recorded", kwargs["partial_notice"])
        self.assertIn("Save will try again", kwargs["partial_notice"])
        dialog_cls.return_value.exec.assert_called_once()

        # The real dialog, opened that way: Save records the run (and does not say it was recorded before).
        dlg = env.open_dialog(record_pending=True)
        dlg._on_save()
        self.assertEqual(env.snapshot(), _GOLDEN["live_full"]["after"])

    def test_view_with_no_dialog_warns_immediately(self):
        from app.views.detail_chess_log_charts_view import DetailChessLogChartsView
        view = DetailChessLogChartsView({})
        with patch("app.views.detail_chess_log_charts_view.MessageDialog.show_warning") as warn:
            view._on_check_record_failed("not recorded", False)
        warn.assert_called_once()
        self.assertIsNone(view._pending_record_failure)


# ---------------------------------------------------------------------------
# Every way a run can end with answers classified
# ---------------------------------------------------------------------------

def _shallow_result(success=True, unparsed=()):
    from app.services.chess_log_shallow_service import ShallowResult
    return ShallowResult(
        success=success, shallow_keys=frozenset(), error=None if success else "timed out",
        usage=None, model="m", unparsed_indices=tuple(unparsed),
    )


@requires_qt
class TestEveryRunEndRecords(unittest.TestCase):
    def _thread(self, env, with_three=False):
        from app.controllers.chess_log_charts_controller import ChessLogShallowThread
        g1, _g2, g3 = env.games
        legacy = [(0, g1, "0", "CLAMP", "I blundered"), (1, g1, "0.0", "CLAMP", "deeper note")]
        three = [(0, g3, "0", "3x3", "a", "b", "c", "d")] if with_three else []
        thread = ChessLogShallowThread(
            games=env.games, provider="anthropic", model="m", api_key="k", base_url_override=None,
            config={}, timeout_seconds=5, legacy_notes=legacy, three_notes=three,
        )
        out = {"ready": [], "failed": [], "salvaged": []}
        thread.shallow_ready.connect(lambda sk, vk, ck, u, ml: out["ready"].append(ck))
        thread.shallow_failed.connect(out["failed"].append)
        thread.shallow_salvaged.connect(lambda sk, vk, ck, u, ml: out["salvaged"].append(ck))
        return thread, out

    def test_cancelled_after_the_first_call_hands_back_what_it_classified(self):
        env = Env("live_full")
        thread, out = self._thread(env, with_three=True)

        def classify_then_cancel(**kw):
            thread.cancel()
            return _shallow_result()
        with patch("app.services.chess_log_shallow_service.classify_notes", side_effect=classify_then_cancel), \
             patch("app.services.chess_log_shallow_service.classify_notes_3x3") as three:
            thread.run()
        three.assert_not_called()
        g1 = env.games[0]
        self.assertEqual(out["salvaged"], [frozenset({(g1, "0", "CLAMP", ""), (g1, "0.0", "CLAMP", "")})])
        self.assertEqual((out["ready"], out["failed"]), ([], []))

    def test_cancelled_before_anything_was_classified_hands_back_nothing(self):
        env = Env("live_full")
        thread, out = self._thread(env)
        thread.cancel()
        thread.run()
        self.assertEqual(out, {"ready": [], "failed": [], "salvaged": []})

    def test_unexpected_error_after_the_first_call_hands_back_the_first_call(self):
        env = Env("live_full")
        thread, out = self._thread(env, with_three=True)
        with patch("app.services.chess_log_shallow_service.classify_notes", return_value=_shallow_result()), \
             patch("app.services.chess_log_shallow_service.classify_notes_3x3", side_effect=RuntimeError("boom")):
            thread.run()
        g1 = env.games[0]
        self.assertEqual(out["salvaged"], [frozenset({(g1, "0", "CLAMP", ""), (g1, "0.0", "CLAMP", "")})])
        self.assertEqual(len(out["failed"]), 1)
        self.assertIn("Unexpected error", out["failed"][0])
        self.assertEqual(out["ready"], [])

    def test_unexpected_error_with_nothing_classified_hands_back_nothing(self):
        env = Env("live_full")
        thread, out = self._thread(env)
        with patch("app.services.chess_log_shallow_service.classify_notes", side_effect=RuntimeError("boom")):
            thread.run()
        self.assertEqual(out["salvaged"], [])
        self.assertEqual(len(out["failed"]), 1)

    def test_second_call_failing_or_timing_out_still_ends_in_a_recorded_ready(self):
        env = Env("live_full")
        thread, out = self._thread(env, with_three=True)
        with patch("app.services.chess_log_shallow_service.classify_notes", return_value=_shallow_result()), \
             patch("app.services.chess_log_shallow_service.classify_notes_3x3",
                   return_value=_shallow_result(success=False)):
            thread.run()
        g1 = env.games[0]
        self.assertEqual(out["ready"], [frozenset({(g1, "0", "CLAMP", ""), (g1, "0.0", "CLAMP", "")})])
        self.assertEqual((out["failed"], out["salvaged"]), ([], []))

    def test_first_call_failing_does_not_lose_the_second(self):
        env = Env("live_full")
        thread, out = self._thread(env, with_three=True)
        with patch("app.services.chess_log_shallow_service.classify_notes",
                   return_value=_shallow_result(success=False)), \
             patch("app.services.chess_log_shallow_service.classify_notes_3x3", return_value=_shallow_result()):
            thread.run()
        self.assertEqual(len(out["ready"]), 1)
        self.assertEqual({k[2] for k in out["ready"][0]}, {"3x3"})

    def test_salvaged_answers_are_recorded_without_a_results_dialog(self):
        env = Env("live_partial")
        charts = _charts(env)
        shallow, vague, classified = env.run_result()
        ready = []
        charts.shallow_ready.connect(lambda *a: ready.append(a))
        charts._on_shallow_thread_salvaged(shallow, vague, classified, None, RUN_INFO["model"])
        self.assertEqual(ready, [])
        snap = env.snapshot()
        self.assertEqual([s["tags"] for s in snap], [a["tags"] for a in _GOLDEN["live_partial"]["after"]])
        env.dc.mark_database_unsaved.assert_called_with(env.db_model)

    def test_run_that_finishes_after_the_tab_moved_on_is_still_recorded(self):
        env = Env("live_partial")
        charts = _charts(env)
        charts._shallow_launch_gen = charts._game_set_generation - 1
        ready = []
        charts.shallow_ready.connect(lambda *a: ready.append(a))
        shallow, vague, classified = env.run_result()
        charts._on_shallow_thread_ready(shallow, vague, classified, None, RUN_INFO["model"])
        self.assertEqual(ready, [])
        self.assertIn("check_hash", env.snapshot()[0]["tags"]["0"][0])

    def test_salvage_failure_is_reported(self):
        env = Env("live_partial")
        charts = _charts(env)
        failures = []
        charts.check_record_failed.connect(lambda msg, follows: failures.append((msg, follows)))
        shallow, vague, classified = env.run_result()
        with patch(_STORE, return_value=False):
            charts._on_shallow_thread_salvaged(shallow, vague, classified, None, RUN_INFO["model"])
        self.assertEqual(len(failures), 1)
        self.assertFalse(failures[0][1])


# ---------------------------------------------------------------------------
# Nothing Flagged
# ---------------------------------------------------------------------------

@requires_qt
class TestNothingFlaggedIsAPlainMessage(unittest.TestCase):
    def test_plain_ok_message_and_results_already_recorded(self):
        from app.views.detail_chess_log_charts_view import DetailChessLogChartsView
        env = Env("live_full")
        charts = _charts(env)
        classified = frozenset(
            (g, pk, "CLAMP", "") for g, pk in ((env.games[0], "0"), (env.games[0], "0.0"), (env.games[0], "0.0.0"))
        )
        view = DetailChessLogChartsView({})
        view._controller = charts
        done = []
        charts.shallow_ready.connect(lambda *a: (done.append(env.clc.has_any_checked_answer(env.games)),
                                                 view._on_shallow_ready(*a)))
        with patch("app.views.detail_chess_log_charts_view.MessageDialog.show_information") as info:
            charts._finish_shallow_run(frozenset(), frozenset(), classified, None, RUN_INFO["model"])
        info.assert_called_once()
        self.assertEqual(done, [True])                       # recorded before the message appeared
        self.assertNotIn("Save", info.call_args[0][2])
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        self.assertEqual(S.load_check_run(env.games[0])["model"], RUN_INFO["model"])
        self.assertIn("check_hash", env.snapshot()[0]["tags"]["0"][0])
        env.dc.mark_database_unsaved.assert_called_with(env.db_model)

    def test_message_dialog_has_a_single_ok_button_and_the_save_cancel_dialog_is_gone(self):
        from PyQt6.QtWidgets import QPushButton
        from app.views.dialogs.message_dialog import MessageDialog
        dlg = MessageDialog({}, "Nothing Flagged", "msg", "information")
        self.assertEqual([b.text() for b in dlg.findChildren(QPushButton)], ["OK"])
        self.assertIsNone(importlib.util.find_spec("app.views.dialogs.chess_log_save_message_dialog"))


# ---------------------------------------------------------------------------
# Log this moment / Clear write into the game at once
# ---------------------------------------------------------------------------

def _controller_with_active_game():
    from app.controllers.chess_log_controller import ChessLogController
    from app.models.database_model import GameData
    game = GameData(game_number=1, pgn=MAINLINE_PGN)
    gm = MagicMock()
    gm.active_game = game
    gm.get_active_path.return_value = (0,)
    gc = MagicMock()
    gc.get_game_model.return_value = gm
    dc = MagicMock()
    db_model = MagicMock()
    dc.find_database_model_for_game.return_value = db_model
    ctrl = ChessLogController({}, gc, database_controller=dc)
    return ctrl, game, dc, db_model


@requires_qt
class TestLogAndClearWriteIntoTheGame(unittest.TestCase):
    ENTRY = [{"preset": "CLAMP", "cat": "C", "why": "forgot to check"}]

    def test_ok_writes_the_moment_into_the_game_and_marks_the_database_unsaved(self):
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        ctrl, game, dc, db_model = _controller_with_active_game()
        self.assertTrue(ctrl.add_moment_at_active_path(self.ENTRY))
        stored = S.load_tags(game)
        self.assertEqual([e["why"] for es in stored.values() for e in es], ["forgot to check"])
        self.assertTrue(game.has_chess_log_tags)
        dc.mark_database_unsaved.assert_called_once_with(db_model)

    def test_failed_write_keeps_nothing_and_says_so(self):
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        ctrl, game, dc, _ = _controller_with_active_game()
        with patch(_STORE, return_value=False):
            self.assertFalse(ctrl.add_moment_at_active_path(self.ENTRY))
        self.assertEqual(S.load_tags(game), {})
        self.assertEqual(ctrl.get_tags_for_current_game(), {})
        self.assertFalse(game.has_chess_log_tags)
        dc.mark_database_unsaved.assert_not_called()

    def test_moves_list_tells_the_user_the_moment_was_not_saved(self):
        from app.models.moveslist_model import MovesListModel
        from app.views.detail_moveslist_view import DetailMovesListView
        from PyQt6.QtCore import QModelIndex
        ctrl, game, _dc, _ = _controller_with_active_game()
        view = DetailMovesListView(config={})
        view._chess_log_controller = ctrl
        view._game_model = ctrl._game_controller.get_game_model()
        view._game_controller = ctrl._game_controller
        move = MagicMock(white_move="e4", black_move=None, move_number=1)
        view._moveslist_model = MagicMock()
        view._moveslist_model.get_move.return_value = move
        index = MagicMock(spec=QModelIndex)
        index.isValid.return_value = True
        index.row.return_value = 0
        index.column.return_value = MovesListModel.COL_WHITE
        with patch("app.views.dialogs.moment_dialog.MomentDialog.tag_moment", return_value=self.ENTRY), \
             patch(_STORE, return_value=False), \
             patch("app.views.dialogs.message_dialog.MessageDialog.show_warning") as warn:
            view._on_tag_moment(index)
        warn.assert_called_once()
        self.assertIn("NOT saved", warn.call_args[0][2])

    def test_clear_writes_the_clear_into_the_game_and_marks_the_database_unsaved(self):
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        ctrl, game, dc, db_model = _controller_with_active_game()
        ctrl.add_moment_at_active_path(self.ENTRY)
        dc.mark_database_unsaved.reset_mock()
        self.assertTrue(ctrl.clear_tags_for_current_game())
        self.assertEqual(S.load_tags(game), {})
        self.assertFalse(game.has_chess_log_tags)
        dc.mark_database_unsaved.assert_called_once_with(db_model)

    def test_clear_asks_first_and_cancel_changes_nothing(self):
        from app.main_window import MainWindow
        mw = MagicMock()
        mw.config = {}
        clc = mw.controller.get_chess_log_controller.return_value
        with patch("app.main_window.ConfirmationDialog.show_confirmation", return_value=False) as ask:
            MainWindow._clear_chess_log_for_current_game(mw)
        ask.assert_called_once()
        clc.clear_tags_for_current_game.assert_not_called()

    def test_clear_confirmed_writes_and_failure_is_reported(self):
        from app.main_window import MainWindow
        mw = MagicMock()
        mw.config = {}
        clc = mw.controller.get_chess_log_controller.return_value
        clc.clear_tags_for_current_game.return_value = True
        with patch("app.main_window.ConfirmationDialog.show_confirmation", return_value=True):
            MainWindow._clear_chess_log_for_current_game(mw)
        clc.clear_tags_for_current_game.assert_called_once()
        mw.controller.set_status.assert_called_with("Chess Log cleared for current game")
        clc.clear_tags_for_current_game.return_value = False
        with patch("app.main_window.ConfirmationDialog.show_confirmation", return_value=True), \
             patch("app.main_window.MessageDialog.show_warning") as warn:
            MainWindow._clear_chess_log_for_current_game(mw)
        self.assertIn("NOT cleared", warn.call_args[0][2])

    def test_there_is_no_separate_save_step_left(self):
        ctrl, _g, _d, _m = _controller_with_active_game()
        for name in ("save_tags_for_current_game", "save_all_dirty_games", "has_dirty_games",
                     "set_check_run_for_game", "_dirty_games", "_pending_check_runs"):
            self.assertFalse(hasattr(ctrl, name), name)
        from app.main_window import MainWindow
        for name in ("_save_chess_log_for_current_game", "_save_chess_logs_for_all_games"):
            self.assertFalse(hasattr(MainWindow, name), name)


# ---------------------------------------------------------------------------
# Show Logged Moments: Cancel discards, Save writes straight into the games
# ---------------------------------------------------------------------------

@requires_qt
class TestShowLoggedMomentsSaveAndCancel(unittest.TestCase):
    def _dialog(self):
        from app.views.dialogs.show_tags_dialog import ShowTagsDialog
        env = Env("saved")
        dlg = ShowTagsDialog(config={}, games=[env.games[0]], controller=env.clc)
        i = next(i for i, (pk, pr, _e) in enumerate(dlg._rows_data) if pk == "0")
        widget = dlg._row_widgets[i]
        widget.get_current_entries = lambda: [
            {**e, "why": "an edited answer"} for e in dlg._rows_data[i][2]
        ]
        env.dc.mark_database_unsaved.reset_mock()
        return env, dlg

    def test_cancel_discards_the_edit(self):
        env, dlg = self._dialog()
        before = env.snapshot()
        dlg.reject()
        self.assertEqual(env.snapshot(), before)
        env.dc.mark_database_unsaved.assert_not_called()

    def test_save_writes_the_edit_into_the_game_and_marks_the_database_unsaved(self):
        env, dlg = self._dialog()
        dlg._on_save()
        self.assertEqual(env.snapshot()[0]["tags"]["0"][0]["why"], "an edited answer")
        env.dc.mark_database_unsaved.assert_called_with(env.db_model)

    def test_save_that_cannot_write_stays_open_and_says_so(self):
        env, dlg = self._dialog()
        with patch(_STORE, return_value=False), \
             patch("app.views.dialogs.show_tags_dialog.MessageDialog.show_warning") as warn:
            dlg._on_save()
        warn.assert_called_once()
        self.assertEqual(dlg.result(), 0)
        self.assertEqual(env.snapshot()[0]["tags"]["0"][0]["why"], "I blundered")


if __name__ == "__main__":
    unittest.main()

"""#98, #104: a Check Logs run that flags nothing records its checks itself (no Nothing Flagged Save).

The AI response is stubbed throughout (no API calls).  Real ChessLogController,
real ChessLogTabController and real PGN round-trips; only the database
controller is faked.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_REPO = Path(__file__).resolve().parent.parent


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

MAINLINE_PGN = (
    '[Event "T"][Site "?"][Date "2026.01.01"]'
    '[Round "?"][White "W"][Black "B"][Result "*"]\n\n'
    "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *\n"
)

_CONFIG = {
    "ui": {"dialogs": {"chess_log_messages": {"shallow_notes": {
        "none_found": {
            "title": "Nothing Flagged",
            "message_template": "No shallow notes or vague lessons found — great job.",
        },
    }}}}
}


class _Env:
    """Two games with logged notes, a real Chess Log controller and a real Chess Log tab controller."""

    def __init__(self, notes=(("0", "note one"), ("0", "note two")), ignore_second=False):
        from app.controllers.chess_log_tab_controller import ChessLogTabController
        from app.controllers.chess_log_controller import ChessLogController
        from app.models.database_model import GameData
        from app.services.chess_log_storage_service import ChessLogStorageService as S

        self.games = [GameData(game_number=i + 1, pgn=MAINLINE_PGN) for i in range(len(notes))]
        gm = MagicMock()
        gm.active_game = None
        gc = MagicMock()
        gc.get_game_model.return_value = gm
        self.db_model = MagicMock()
        pm = MagicMock()
        pm.get_all_database_models.return_value = [self.db_model]
        self.dc = MagicMock()
        self.dc.get_panel_model.return_value = pm
        self.dc.find_database_model_for_game.return_value = self.db_model
        self.dc.get_active_database.return_value = MagicMock(get_all_games=lambda: self.games)
        self.clc = ChessLogController({}, gc, database_controller=self.dc)
        for game, (pk, why) in zip(self.games, notes):
            entry = S.make_entry("3x3", "Why1", why)
            if ignore_second and why == "note two":
                entry = S.make_entry("3x3", "Why1", why, ignore_shallow=True)
            self.clc._multi_cache[id(game)] = {pk: [entry]}
        self.charts = ChessLogTabController(config=_CONFIG, database_controller=self.dc)
        self.charts.set_chess_log_controller(self.clc)
        self.charts._resolve_games = lambda: list(self.games)
        self.charts._cached_shallow_model_label = "Anthropic claude-test"
        self.charts._cached_shallow_timestamp = "2026-11-07T10:00:00Z"

    def classified(self, indexes=(0, 1)):
        return frozenset((self.games[i], "0", "3x3", "Why1") for i in indexes)

    def unchecked(self):
        return self.clc.count_unchecked_answers(self.games)

    def pgn_tags(self):
        """Decoded stored state per game (entry ids are random, so they are dropped)."""
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        def strip(tags):
            return {pk: [{k: v for k, v in e.items() if k != "id"} for e in es] for pk, es in tags.items()}
        return [(strip(S.load_tags(g)), S.load_check_run(g)) for g in self.games]


_MODEL = "Anthropic claude-test"
_STAMP = "2026-11-07T10:00:00Z"


def _record(env, classified, shallow=frozenset(), vague=frozenset()):
    """What a finished Check Logs run does (#104): record its results into the games."""
    return env.charts._record_check_run(shallow, vague, classified, _MODEL, _STAMP)


@requires_qt
class TestCleanRunRecordsItself(unittest.TestCase):
    """#104: a run that flagged nothing records its checks as soon as it finishes (was Save on Nothing Flagged)."""

    def test_run_records_checked_answers_and_marks_database_unsaved(self):
        env = _Env()
        self.assertEqual(env.unchecked(), 2)
        self.assertFalse(env.clc.has_any_checked_answer(env.games))
        self.assertIsNone(_record(env, env.classified()))
        self.assertEqual(env.unchecked(), 0)
        self.assertEqual(env.clc.get_shallow_vague_keys(env.games), (frozenset(), frozenset()))
        self.assertTrue(env.clc.has_any_checked_answer(env.games))
        env.dc.mark_database_unsaved.assert_called_with(env.db_model)
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        self.assertEqual(S.load_check_run(env.games[0]), {"model": _MODEL, "date": _STAMP})

    def test_saved_logs_menu_data_is_nothing_flagged_with_no_unchecked_count(self):
        env = _Env()
        _record(env, env.classified())
        # What Show Shallow/Vague Logs reads: a saved record, no flags, nothing unchecked.
        self.assertTrue(env.clc.has_any_checked_answer(env.games))
        self.assertEqual(env.clc.get_shallow_vague_keys(env.games), (frozenset(), frozenset()))
        self.assertEqual(env.clc.count_unchecked_answers(env.games), 0)


@requires_qt
class TestIgnoredAndUnreadableStayUnchecked(unittest.TestCase):
    def test_ignored_answer_not_recorded(self):
        env = _Env(ignore_second=True)
        # The classifier is never sent the Ignored note, so classified_keys lacks it.
        from app.services.chess_log_shallow_service import build_notes
        three, _ign = build_notes(env.games, env.clc.get_tags_for_game)
        self.assertEqual([n[4] for n in three], ["note one"])
        _record(env, env.classified(indexes=(0,)))
        e1 = env.clc.get_tags_for_game(env.games[0])["0"][0]
        e2 = env.clc.get_tags_for_game(env.games[1])["0"][0]
        self.assertIn("check_hash", e1)
        self.assertNotIn("check_hash", e2)
        # The Ignored answer already counts as checked (honoured Ignore); no new stamp was added.
        self.assertEqual(env.unchecked(), 0)

    def test_unreadable_answer_not_recorded(self):
        env = _Env()
        _record(env, env.classified(indexes=(0,)))
        e1 = env.clc.get_tags_for_game(env.games[0])["0"][0]
        e2 = env.clc.get_tags_for_game(env.games[1])["0"][0]
        self.assertIn("check_hash", e1)
        self.assertNotIn("check_hash", e2)
        self.assertEqual(env.unchecked(), 1)
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        self.assertIsNone(S.load_check_run(env.games[1]))


@requires_qt
class TestZeroAnswerRunRecordsNothing(unittest.TestCase):
    def test_zero_checked_answers_writes_nothing(self):
        env = _Env()
        before = env.pgn_tags()
        self.assertIsNone(_record(env, frozenset()))
        self.assertEqual(env.pgn_tags(), before)
        env.dc.mark_database_unsaved.assert_not_called()


@requires_qt
class TestThreadEnding(unittest.TestCase):
    """Option B: an error only when no note could be read; N is the total sent."""

    def _run(self, result, n_notes):
        from app.controllers.chess_log_tab_controller import ChessLogShallowThread
        from app.models.database_model import GameData
        games = [GameData(game_number=i + 1) for i in range(n_notes)]
        notes = [(i, games[i], f"p/{i}", "3x3", f"note {i}", "", "", "") for i in range(n_notes)]
        thread = ChessLogShallowThread(
            games=games, provider="anthropic", model="m", api_key="k", base_url_override=None,
            config=_CONFIG, timeout_seconds=5, three_notes=notes,
        )
        failed, partial, ready = [], [], []
        thread.shallow_failed.connect(failed.append)
        thread.shallow_partial.connect(partial.append)
        thread.shallow_ready.connect(lambda sk, vk, ck, u, ml: ready.append((sk, vk, ck)))
        with patch("app.services.chess_log_shallow_service.classify_notes_3x3", return_value=result):
            thread.run()
        return failed, partial, ready, games

    @staticmethod
    def _result(unparsed):
        from app.services.chess_log_shallow_service import ShallowResult
        from app.services.ai_service import TokenUsage
        return ShallowResult(
            success=True, shallow_keys=frozenset(), error=None,
            usage=TokenUsage(input_tokens=1, output_tokens=1, reasoning_tokens=None, reported=True),
            model="m", unparsed_indices=tuple(unparsed),
        )

    def test_nothing_readable_is_an_error_with_n_equal_to_total_sent(self):
        failed, partial, ready, _ = self._run(self._result((0, 1, 2, 3, 4)), 5)
        self.assertEqual(len(failed), 1)
        self.assertIn("None of the 5 notes", failed[0])
        self.assertEqual((partial, ready), ([], []))

    def test_some_readable_none_flagged_emits_partial_then_ready_with_classified_keys(self):
        failed, partial, ready, games = self._run(self._result((1, 3)), 5)
        self.assertEqual(failed, [])
        self.assertEqual(len(partial), 1)
        self.assertEqual(len(ready), 1)
        sk, vk, ck = ready[0]
        self.assertEqual((sk, vk), (frozenset(), frozenset()))
        self.assertEqual(ck, frozenset(
            (games[i], f"p/{i}", "3x3", cat)
            for i in (0, 2, 4) for cat in ("Why1", "Why2", "Why3", "Why4")
        ))

    def test_all_readable_none_flagged_is_ready_only(self):
        failed, partial, ready, games = self._run(self._result(()), 3)
        self.assertEqual((failed, partial), ([], []))
        self.assertEqual(len(ready[0][2]), 12)  # three notes x four answers


@requires_qt
class TestRunRecordingFixture(unittest.TestCase):
    """Fixed fixture → exact entries a run records (pinned from the pre-#104 dialog Save)."""

    def test_mixed_run_writes_flags_hashes_and_clears_stale(self):
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        env = _Env(notes=(("0", "shallow note"), ("0", "good note"), ("0", "unread note")))
        # Stale flag on the 'good' note, which this run now judges clean.
        env.clc._multi_cache[id(env.games[1])] = {"0": [S.make_entry("3x3", "Why1", "good note", is_shallow=True)]}
        sk = frozenset({(env.games[0], "0", "3x3", "Why1")})
        ck = env.classified(indexes=(0, 1))     # game 3's note is unread
        _record(env, ck, shallow=sk)
        e0 = env.clc.get_tags_for_game(env.games[0])["0"][0]
        e1 = env.clc.get_tags_for_game(env.games[1])["0"][0]
        e2 = env.clc.get_tags_for_game(env.games[2])["0"][0]
        self.assertTrue(e0["is_shallow"])
        self.assertEqual(e0["check_hash"], S.compute_check_hash("shallow note"))
        self.assertFalse(e1.get("is_shallow"))
        self.assertEqual(e1["check_hash"], S.compute_check_hash("good note"))
        self.assertNotIn("check_hash", e2)
        self.assertIsNotNone(S.load_check_run(env.games[0]))
        self.assertIsNotNone(S.load_check_run(env.games[1]))
        self.assertIsNone(S.load_check_run(env.games[2]))


class TestOwnerGuards98(unittest.TestCase):
    """Only commit_check_record writes a run's check record; only two callers reach it (#104)."""

    @staticmethod
    def _trees():
        for path in sorted((_REPO / "app").rglob("*.py")):
            yield path.relative_to(_REPO).as_posix(), ast.parse(path.read_text(encoding="utf-8"))

    def _uses(self, name):
        hits = set()
        for rel, tree in self._trees():
            for node in ast.walk(tree):
                if ((isinstance(node, ast.Attribute) and node.attr == name)
                        or (isinstance(node, ast.Name) and node.id == name)):
                    hits.add(rel)
        return hits

    def test_commit_check_record_is_used_only_by_its_two_callers(self):
        self.assertEqual(self._uses("commit_check_record"), {
            "app/views/dialogs/show_shallow_tags_dialog.py",
            "app/controllers/chess_log_tab_controller.py",
        })

    def test_there_is_no_queue_of_pending_check_runs(self):
        self.assertEqual(self._uses("set_check_run_for_game"), set())
        self.assertEqual(self._uses("_pending_check_runs"), set())

    def test_check_hash_is_stamped_only_by_the_service_and_edit_paths(self):
        stampers = set()
        for rel, tree in self._trees():
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for t in node.targets:
                        if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                                and t.slice.value == "check_hash"):
                            stampers.add(rel)
        self.assertEqual(stampers, {
            "app/services/chess_log_check_record_service.py",   # Check Logs runs
            "app/services/chess_log_storage_service.py",        # make_entry
            "app/views/dialogs/logged_moments.py",              # Show Logged Moments edits (entry assembly, #106)
        })

    def test_dialog_save_does_not_write_the_store_itself(self):
        src = (_REPO / "app/views/dialogs/show_shallow_tags_dialog.py").read_text(encoding="utf-8")
        for name in ("replace_entries_at_path_for_game", "save_games"):
            self.assertNotIn(name, src)


if __name__ == "__main__":
    unittest.main()

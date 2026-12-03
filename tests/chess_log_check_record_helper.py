"""Invented-data scenarios for the Check Logs record (#104).

Used by ``test_chess_log_check_record_104.py`` and by the one-off script that
captured ``tests/fixtures/chess_log_check_record_golden_104.json`` from the
pre-#104 dialog Save.  Real ChessLogController and real PGN round-trips; only
the database controller is a mock.  All games and notes are invented.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, FrozenSet, List, Tuple
from unittest.mock import MagicMock

MAINLINE_PGN = (
    '[Event "T"][Site "?"][Date "2026.01.01"]'
    '[Round "?"][White "W"][Black "B"][Result "*"]\n\n'
    "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *\n"
)

RUN_INFO = {"model": "Anthropic claude-test", "date": "2026-11-07T10:00:00Z"}

SCENARIOS = ("live_full", "live_partial", "saved")


class Env:
    """Three invented games (3x3 moments) stored on their PGNs, plus a real controller."""

    def __init__(self, scenario: str) -> None:
        from app.controllers.chess_log_controller import ChessLogController
        from app.models.database_model import GameData
        from app.services.chess_log_storage_service import ChessLogStorageService as S

        self.scenario = scenario
        self.games = [GameData(game_number=i + 1, pgn=MAINLINE_PGN) for i in range(3)]
        g1, g2, g3 = self.games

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

        saved = scenario == "saved"
        mk = S.make_entry
        # Game 1, one answer per moment: "0" flagged shallow, "0.0" clean with a stale chip,
        # "0.0.0" never checked.
        S.store_tags(g1, {
            "0": [mk("3x3", "Why1", "I blundered", is_shallow=saved)],
            "0.0": [mk("3x3", "Why1", "A longer, deeper note about my plan", is_shallow=not saved)],
            "0.0.0": [mk("3x3", "Why1", "another note")],
        }, {})
        # Game 2: two answers with one note.  Saved mode: only one entry carries the chip.
        S.store_tags(g2, {
            "0": [mk("3x3", "Why1", "forgot the check", is_shallow=True),
                  mk("3x3", "Why2", "forgot the check", is_shallow=not saved)],
        }, {})
        # 3x3: Why2's Ignore is honoured but its chip is missing (inference-repair case).
        S.store_tags(g3, {
            "0": [mk("3x3", "Why1", "dunno"),
                  mk("3x3", "Why2", "no idea", ignore_shallow=True,
                     ignore_text_hash=hashlib.sha256(b"no idea").hexdigest()),
                  mk("3x3", "Why3", "A reasoned answer with real content"),
                  mk("3x3", "Why4", "be careful", is_vague=saved)],
        }, {})

        self.clc = ChessLogController({}, gc, database_controller=self.dc)
        self.dc.mark_database_unsaved.reset_mock()

    # -- run results (what the classifier returned) ------------------------

    def run_result(self) -> Tuple[FrozenSet, FrozenSet, FrozenSet]:
        """(shallow_keys, vague_keys, classified_keys) for this scenario's run."""
        g1, g2, g3 = self.games
        if self.scenario == "saved":
            shallow, vague = self.clc.get_shallow_vague_keys(self.games)
            return shallow, vague, frozenset()
        one = lambda g, pk: (g, pk, "3x3", "Why1")
        if self.scenario == "live_full":
            classified = {
                one(g1, "0"), one(g1, "0.0"), one(g1, "0.0.0"),
                (g2, "0", "3x3", "Why1"), (g2, "0", "3x3", "Why2"),
                (g3, "0", "3x3", "Why1"), (g3, "0", "3x3", "Why3"), (g3, "0", "3x3", "Why4"),
            }
            shallow = {one(g1, "0"), (g2, "0", "3x3", "Why1"), (g2, "0", "3x3", "Why2"),
                       (g3, "0", "3x3", "Why1")}
            vague = {(g3, "0", "3x3", "Why4")}
            return frozenset(shallow), frozenset(vague), frozenset(classified)
        # live_partial: game 1's "0.0.0" note and game 3's note could not be read.
        classified = {one(g1, "0"), one(g1, "0.0"), (g2, "0", "3x3", "Why1"), (g2, "0", "3x3", "Why2")}
        shallow = {one(g1, "0"), (g2, "0", "3x3", "Why1"), (g2, "0", "3x3", "Why2")}
        return frozenset(shallow), frozenset(), frozenset(classified)

    def check_run_info(self):
        return None if self.scenario == "saved" else dict(RUN_INFO)

    def open_dialog(self, record_pending: bool = False):
        from app.views.dialogs.show_shallow_tags_dialog import ShowShallowTagsDialog
        shallow, vague, classified = self.run_result()
        extra = {"record_pending": True} if record_pending else {}
        return ShowShallowTagsDialog(
            config={}, games=self.games, controller=self.clc,
            shallow_keys=shallow, vague_keys=vague, classified_keys=classified,
            check_run_info=self.check_run_info(),
            saved_mode=self.scenario == "saved",
            **extra,
        )

    def snapshot(self) -> List[Dict[str, Any]]:
        """Stored state per game, from the PGN itself (entry ids and creation times vary, so dropped)."""
        from app.services.chess_log_storage_service import ChessLogStorageService as S
        out = []
        for g in self.games:
            tags = S.load_tags(g)
            out.append({
                "tags": {pk: [{k: v for k, v in e.items() if k not in ("id", "created")} for e in es]
                         for pk, es in sorted(tags.items())},
                "check_run": S.load_check_run(g),
            })
        return out

"""Tests for chess_log_stats_service: the report counts."""

from __future__ import annotations

import unittest

from app.models.database_model import GameData
from app.services.chess_log_storage_service import ChessLogStorageService
from app.services.chess_log_stats_service import (
    SHALLOW_FLAG_LABEL,
    compute_narrative_counts,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_PGN = (
    '[Event "Test"]\n'
    '[Site "?"]\n'
    '[Date "{date}"]\n'
    '[Round "?"]\n'
    '[White "{white}"]\n'
    '[Black "{black}"]\n'
    '[Result "*"]\n'
    '\n1. e4 e5 2. Nf3 Nc6 3. Bb5 *\n'
)


def _make_game(
    white: str = "Alice",
    black: str = "Bob",
    date: str = "2025.01.15",
    entries_per_path: dict | None = None,
) -> GameData:
    pgn = _BASE_PGN.format(white=white, black=black, date=date)
    game = GameData(game_number=1, pgn=pgn, white=white, black=black, date=date)
    if entries_per_path:
        ChessLogStorageService.store_tags(game, entries_per_path)
    return game


def _why_entry(cat: str = "Why1", why: str = "") -> dict:
    return ChessLogStorageService.make_entry("3x3", cat, why)


class TestOtherPresetsAreIgnored(unittest.TestCase):
    """Moments of other presets (CLAMP, CCT) never reach the counts."""

    def _legacy_game(self, date="2025.01.15", preset="CLAMP", cat="C"):
        return _make_game(date=date, entries_per_path={
            "0": [ChessLogStorageService.make_entry(preset, cat, "old note")],
        })

    def test_legacy_moments_are_not_counted(self):
        game = _make_game(entries_per_path={
            "0": [ChessLogStorageService.make_entry("CLAMP", "C", "old", is_shallow=True)],
            "0.0.0": [_why_entry("Why1", "kept")],
        })
        counts = compute_narrative_counts(
            [game], ChessLogStorageService.load_resolved_paths
        )
        self.assertEqual(counts, (1, 1, 1, 0))


# ---------------------------------------------------------------------------
# compute_narrative_counts
# ---------------------------------------------------------------------------

class TestComputeNarrativeCounts(unittest.TestCase):
    """Tests for compute_narrative_counts — N/G/M/S counting logic."""

    _BASE_PGN = (
        '[Event "Test"]\n[Site "?"]\n[Date "2025.06.01"]\n'
        '[Round "?"]\n[White "{white}"]\n[Black "{black}"]\n'
        '[Result "*"]\n\n1. e4 e5 2. Nf3 Nc6 3. Bb5 *\n'
    )
    # Depth-1 path = White move; depth-2 path = Black move.
    _WHITE_PATH = "0"          # path_key depth 1 → White's move
    _BLACK_PATH = "0.0"        # path_key depth 2 → Black's move

    def _make_game(self, white="Alice", black="Bob", entries_per_path=None):
        pgn = self._BASE_PGN.format(white=white, black=black)
        game = GameData(game_number=1, pgn=pgn, white=white, black=black, date="2025.06.01")
        if entries_per_path:
            ChessLogStorageService.store_tags(game, entries_per_path)
        return game

    def _get_tags(self, game):
        return ChessLogStorageService.load_resolved_paths(game)

    def _counts(self, games):
        return compute_narrative_counts(games, self._get_tags)

    def test_no_games(self):
        n, g, m, s = self._counts([])
        self.assertEqual((n, g, m, s), (0, 0, 0, 0))

    def test_game_no_moments_counts_n_not_g(self):
        game = self._make_game()   # no entries_per_path → has_chess_log_tags=False
        n, g, m, s = self._counts([game])
        self.assertEqual(n, 1)
        self.assertEqual(g, 0)
        self.assertEqual(m, 0)
        self.assertEqual(s, 0)

    def test_unflagged_moment_not_counted_in_s(self):
        # No is_shallow/is_vague → never-checked → s=0
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why text")
        game = self._make_game(entries_per_path={self._WHITE_PATH: [e]})
        n, g, m, s = self._counts([game])
        self.assertEqual((n, g, m, s), (1, 1, 1, 0))

    def test_shallow_flagged_answer_counted_in_s(self):
        # is_shallow=True → counted in s
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why", is_shallow=True)
        game = self._make_game(entries_per_path={self._WHITE_PATH: [e]})
        n, g, m, s = self._counts([game])
        self.assertEqual((n, g, m, s), (1, 1, 1, 1))

    def test_shallow_ignored_still_counted_in_s(self):
        # is_shallow=True, ignore_shallow=True → Ignored flag still counts in s
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why", is_shallow=True, ignore_shallow=True
        )
        game = self._make_game(entries_per_path={self._WHITE_PATH: [e]})
        n, g, m, s = self._counts([game])
        self.assertEqual((n, g, m, s), (1, 1, 1, 1))

    def test_3x3_vague_lesson_counted_in_s(self):
        # Why4 with is_vague=True → counted in s
        entries = [
            ChessLogStorageService.make_entry("3x3", "Why1", "w1"),
            ChessLogStorageService.make_entry("3x3", "Why2", "w2"),
            ChessLogStorageService.make_entry("3x3", "Why3", "w3"),
            ChessLogStorageService.make_entry("3x3", "Why4", "w4", is_vague=True),
        ]
        game = self._make_game(entries_per_path={self._WHITE_PATH: entries})
        n, g, m, s = self._counts([game])
        self.assertEqual((n, g, m, s), (1, 1, 1, 1))

    def test_3x3_shallow_why2_ignored_still_counted_in_s(self):
        # Why2 is_shallow=True, Ignored → Ignored flag still counts in s
        entries = [
            ChessLogStorageService.make_entry("3x3", "Why1", "w1"),
            ChessLogStorageService.make_entry(
                "3x3", "Why2", "w2", is_shallow=True, ignore_shallow=True
            ),
            ChessLogStorageService.make_entry("3x3", "Why3", "w3"),
            ChessLogStorageService.make_entry("3x3", "Why4", "w4"),
        ]
        game = self._make_game(entries_per_path={self._WHITE_PATH: entries})
        n, g, m, s = self._counts([game])
        self.assertEqual((n, g, m, s), (1, 1, 1, 1))

    def test_moments_on_both_sides_all_count(self):
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why")
        game = self._make_game(entries_per_path={self._WHITE_PATH: [e], self._BLACK_PATH: [e]})
        n, g, m, s = self._counts([game])
        self.assertEqual((n, g, m), (1, 1, 2))

    def test_multiple_flags_on_one_moment_count_once(self):
        # 3x3 moment with multiple entries, each is_shallow=True → still s=1
        entries = [
            ChessLogStorageService.make_entry("3x3", "Why1", "note1", is_shallow=True),
            ChessLogStorageService.make_entry("3x3", "Why2", "note2", is_shallow=True),
        ]
        game = self._make_game(entries_per_path={self._WHITE_PATH: entries})
        n, g, m, s = self._counts([game])
        self.assertEqual(s, 1)

    def test_never_checked_moment_not_counted_in_s(self):
        # No is_shallow/is_vague set → never-checked → s=0
        e = ChessLogStorageService.make_entry("3x3", "Why1", "note without check")
        game = self._make_game(entries_per_path={self._WHITE_PATH: [e]})
        n, g, m, s = self._counts([game])
        self.assertEqual(s, 0)

    def test_combined_set_exact_counts(self):
        """Full test: N=6, G=5, M=6, S=4.

        g2 (Shallow) and g3 (Shallow Ignored) both count in s — Ignored
        flags count.  g4 (3x3 Vague) and g5 (3x3 Shallow Ignored) likewise.
        g1 (unflagged) does not.
        """
        # Game 1: Alice White, White path unflagged (s=0), Black path counts too
        g1 = self._make_game(entries_per_path={
            self._WHITE_PATH: [ChessLogStorageService.make_entry("3x3", "Why1", "why")],
            self._BLACK_PATH: [ChessLogStorageService.make_entry("3x3", "Why1", "opp")],
        })
        # Game 2: Alice White, White path Shallow (s+1)
        g2 = self._make_game(entries_per_path={
            self._WHITE_PATH: [ChessLogStorageService.make_entry("3x3", "Why1", "why", is_shallow=True
            )],
        })
        # Game 3: Alice White, White path Shallow Ignored (s+1 — Ignored counts)
        g3 = self._make_game(entries_per_path={
            self._WHITE_PATH: [ChessLogStorageService.make_entry("3x3", "Why1", "why", is_shallow=True, ignore_shallow=True
            )],
        })
        # Game 4: Alice White, 3x3 with Vague Lesson (s+1)
        g4 = self._make_game(entries_per_path={
            self._WHITE_PATH: [
                ChessLogStorageService.make_entry("3x3", "Why1", "w1"),
                ChessLogStorageService.make_entry("3x3", "Why2", "w2"),
                ChessLogStorageService.make_entry("3x3", "Why3", "w3"),
                ChessLogStorageService.make_entry("3x3", "Why4", "w4", is_vague=True),
            ],
        })
        # Game 5: Alice White, 3x3 Why2 Shallow Ignored (s+1 — Ignored counts)
        g5 = self._make_game(entries_per_path={
            self._WHITE_PATH: [
                ChessLogStorageService.make_entry("3x3", "Why1", "w1"),
                ChessLogStorageService.make_entry(
                    "3x3", "Why2", "w2", is_shallow=True, ignore_shallow=True
                ),
                ChessLogStorageService.make_entry("3x3", "Why3", "w3"),
                ChessLogStorageService.make_entry("3x3", "Why4", "w4"),
            ],
        })
        # Game 6: Alice White, no chess log tags
        g6 = self._make_game()

        n, g, m, s = self._counts([g1, g2, g3, g4, g5, g6])
        self.assertEqual(n, 6, f"N expected 6, got {n}")
        self.assertEqual(g, 5, f"G expected 5, got {g}")
        self.assertEqual(m, 6, f"M expected 6, got {m}")
        self.assertEqual(s, 4, f"S expected 4, got {s}")


# ---------------------------------------------------------------------------
# Flagged-count label
# ---------------------------------------------------------------------------

class TestShallowFlagLabel(unittest.TestCase):
    def test_label_is_shallow_vague(self):
        self.assertEqual(SHALLOW_FLAG_LABEL, "Shallow/Vague")

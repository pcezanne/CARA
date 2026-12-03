"""Tests for chess_log_stats_service: the player list and the report counts."""

from __future__ import annotations

import unittest

from app.models.database_model import GameData
from app.services.chess_log_storage_service import ChessLogStorageService
from app.services.chess_log_stats_service import (
    SHALLOW_FLAG_LABEL,
    compute_narrative_counts,
    get_all_players,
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


# ---------------------------------------------------------------------------
# get_all_players
# ---------------------------------------------------------------------------

class TestGetAllPlayers(unittest.TestCase):
    """get_all_players: threshold >= 2 logged games, sorted by count desc then name.

    Path key conventions (from pgn_variation_path.py):
      "0"   → length 1 (odd)  → White just moved
      "0.0" → length 2 (even) → Black just moved
    """

    # White's move tagged, Black's move tagged, or both.
    _WHITE_TAG = {"0": [_why_entry("C")]}
    _BLACK_TAG = {"0.0": [_why_entry("C")]}
    _BOTH_TAG  = {"0": [_why_entry("C")], "0.0": [_why_entry("C")]}

    def _white_tagged(self, white="Alice", black="Bob", date="2025.01.15"):
        """Game where only White's move is tagged."""
        return _make_game(white=white, black=black, date=date, entries_per_path=self._WHITE_TAG)

    def _black_tagged(self, white="Alice", black="Bob", date="2025.01.15"):
        """Game where only Black's move is tagged."""
        return _make_game(white=white, black=black, date=date, entries_per_path=self._BLACK_TAG)

    def _both_tagged(self, white="Alice", black="Bob", date="2025.01.15"):
        """Game where both colors have tagged moves."""
        return _make_game(white=white, black=black, date=date, entries_per_path=self._BOTH_TAG)

    def _untagged(self, white="Alice", black="Bob", date="2025.01.15"):
        return _make_game(white=white, black=black, date=date)

    def _names(self, games):
        return [name for name, _ in get_all_players(games, get_tags_for_game=ChessLogStorageService.load_resolved_paths)]

    # --- per-color correctness (the bug being fixed) ---

    def test_only_white_tagged_credits_white_not_black(self):
        # ExamplePlayer (White) tags their own moves; ExampleOpponent (Black) tags nothing.
        games = [
            self._white_tagged("ExamplePlayer", "ExampleOpponent", "2025.01.01"),
            self._white_tagged("ExamplePlayer", "ExampleOpponent", "2025.02.01"),
        ]
        names = self._names(games)
        self.assertIn("ExamplePlayer", names)
        self.assertNotIn("ExampleOpponent", names)  # ExampleOpponent's moves were never tagged

    def test_only_black_tagged_credits_black_not_white(self):
        games = [
            self._black_tagged("Alice", "Bob", "2025.01.01"),
            self._black_tagged("Alice", "Bob", "2025.02.01"),
        ]
        names = self._names(games)
        self.assertIn("Bob", names)
        self.assertNotIn("Alice", names)

    def test_both_colors_tagged_credits_both(self):
        games = [
            self._both_tagged("Alice", "Bob", "2025.01.01"),
            self._both_tagged("Alice", "Bob", "2025.02.01"),
        ]
        names = self._names(games)
        self.assertIn("Alice", names)
        self.assertIn("Bob", names)

    def test_untagged_game_credits_neither(self):
        games = [self._untagged("Alice", "Bob")] * 5
        self.assertEqual(get_all_players(games, get_tags_for_game=ChessLogStorageService.load_resolved_paths), [])

    # --- threshold filter ---

    def test_player_with_one_tagged_game_excluded(self):
        games = [self._white_tagged("Alice", "Bob")]
        self.assertNotIn("Alice", self._names(games))

    def test_player_with_two_tagged_games_included(self):
        games = [
            self._white_tagged("Alice", "Opp1", "2025.01.01"),
            self._white_tagged("Alice", "Opp2", "2025.02.01"),
        ]
        self.assertIn("Alice", self._names(games))

    def test_untagged_games_do_not_count_toward_threshold(self):
        # 1 white-tagged + 1 untagged → still only 1 qualifying → excluded
        games = [
            self._white_tagged("Alice", "Bob", "2025.01.01"),
            self._untagged("Alice", "Carlos", "2025.02.01"),
        ]
        self.assertNotIn("Alice", self._names(games))

    def test_empty_names_excluded(self):
        # White name is empty; only Alice (Black) has tagged moves
        games = [
            self._black_tagged(white="", black="Alice", date="2025.01.01"),
            self._black_tagged(white="", black="Alice", date="2025.02.01"),
        ]
        self.assertNotIn("", self._names(games))
        self.assertIn("Alice", self._names(games))

    def test_no_games_returns_empty(self):
        self.assertEqual(get_all_players([], get_tags_for_game=ChessLogStorageService.load_resolved_paths), [])

    def test_returns_tuples_of_name_and_count(self):
        games = [
            self._white_tagged("Alice", "Opp1", "2025.01.01"),
            self._white_tagged("Alice", "Opp2", "2025.02.01"),
        ]
        result = get_all_players(games, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertEqual(result[0], ("Alice", 2))

    # --- sort order ---

    def test_sorted_by_count_descending(self):
        # Alice (White) has 3 tagged games; Bob (White) has 2.
        games = [
            self._white_tagged("Alice", "Opp1", "2025.01.01"),
            self._white_tagged("Alice", "Opp2", "2025.02.01"),
            self._white_tagged("Alice", "Opp3", "2025.03.01"),
            self._white_tagged("Bob", "Opp4", "2025.04.01"),
            self._white_tagged("Bob", "Opp5", "2025.05.01"),
        ]
        names = self._names(games)
        self.assertEqual(names.index("Alice"), 0)
        self.assertEqual(names.index("Bob"), 1)

    def test_ties_broken_by_name_ascending(self):
        games = [
            self._white_tagged("Alice", "Opp1", "2025.01.01"),
            self._white_tagged("Alice", "Opp2", "2025.02.01"),
            self._white_tagged("Carlos", "Opp3", "2025.03.01"),
            self._white_tagged("Carlos", "Opp4", "2025.04.01"),
        ]
        names = self._names(games)
        self.assertLess(names.index("Alice"), names.index("Carlos"))

    def test_player_with_two_logged_games_qualifies(self):
        """A player with 2 games with a logged moment appears in the dropdown."""
        entry = ChessLogStorageService.make_entry("3x3", "Why1", "I attacked too early")
        g1 = _make_game(white="Alice", black="Bob", date="2025.01.01",
                        entries_per_path={"0": [entry]})
        entry2 = ChessLogStorageService.make_entry("3x3", "Why2", "It lost a tempo")
        g2 = _make_game(white="Alice", black="Bob", date="2025.02.01",
                        entries_per_path={"0": [entry2]})
        names = self._names([g1, g2])
        self.assertIn("Alice", names)

    def test_count_is_the_number_of_logged_games_not_moments(self):
        two_moments = {"0": [_why_entry("Why1")], "0.0.0": [_why_entry("Why2")]}
        g1 = _make_game(white="Alice", black="Bob", entries_per_path=two_moments)
        g2 = _make_game(white="Alice", black="Bob", date="2025.02.01",
                        entries_per_path={"0": [_why_entry("Why1")]})
        players = get_all_players(
            [g1, g2], get_tags_for_game=ChessLogStorageService.load_resolved_paths
        )
        self.assertEqual(players, [("Alice", 2)])

    def test_orphan_path_keys_are_not_credited(self):
        g1 = _make_game(white="Alice", black="Bob", entries_per_path={"99999": [_why_entry("Why1")]})
        g2 = _make_game(white="Alice", black="Bob", date="2025.02.01",
                        entries_per_path={"99999": [_why_entry("Why1")]})
        self.assertNotIn("Alice", self._names([g1, g2]))


class TestOtherPresetsAreIgnored(unittest.TestCase):
    """Moments of other presets (CLAMP, CCT) never reach the player list or the counts."""

    def _legacy_game(self, date="2025.01.15", preset="CLAMP", cat="C"):
        return _make_game(date=date, entries_per_path={
            "0": [ChessLogStorageService.make_entry(preset, cat, "old note")],
        })

    def test_player_with_only_legacy_games_is_not_listed(self):
        games = [self._legacy_game("2025.01.01"), self._legacy_game("2025.02.01", "CCT", "Checks")]
        players = get_all_players(
            games, get_tags_for_game=ChessLogStorageService.load_resolved_paths
        )
        self.assertEqual(players, [])

    def test_legacy_games_do_not_add_to_a_players_count(self):
        g1 = _make_game(date="2025.01.01", entries_per_path={"0": [_why_entry("Why1")]})
        g2 = _make_game(date="2025.02.01", entries_per_path={"0": [_why_entry("Why2")]})
        g3 = self._legacy_game("2025.03.01")
        players = get_all_players(
            [g1, g2, g3], get_tags_for_game=ChessLogStorageService.load_resolved_paths
        )
        self.assertEqual(players, [("Alice", 2)])

    def test_legacy_moments_are_not_counted(self):
        game = _make_game(entries_per_path={
            "0": [ChessLogStorageService.make_entry("CLAMP", "C", "old", is_shallow=True)],
            "0.0.0": [_why_entry("Why1", "kept")],
        })
        counts = compute_narrative_counts(
            [game], "Alice", "both", ChessLogStorageService.load_resolved_paths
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

    def _counts(self, games, player="Alice", color_filter="both"):
        return compute_narrative_counts(games, player, color_filter, self._get_tags)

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

    def test_opponent_moment_excluded(self):
        # Black-path moment when filtering for Alice (White) → excluded from m and s
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why")
        game = self._make_game(entries_per_path={self._BLACK_PATH: [e]})
        n, g, m, s = self._counts([game])
        self.assertEqual(n, 1)
        self.assertEqual(g, 0)
        self.assertEqual(m, 0)
        self.assertEqual(s, 0)

    def test_color_filter_white_only(self):
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why")
        game = self._make_game(entries_per_path={self._WHITE_PATH: [e], self._BLACK_PATH: [e]})
        n, g, m, s = self._counts([game], color_filter="white")
        self.assertEqual((n, g, m), (1, 1, 1))

    def test_color_filter_black_counts_only_black_moves_in_games_as_black(self):
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why")
        as_black = self._make_game(white="Bob", black="Alice",
                                   entries_per_path={self._WHITE_PATH: [e], self._BLACK_PATH: [e]})
        as_white = self._make_game(entries_per_path={self._WHITE_PATH: [e]})
        n, g, m, s = self._counts([as_black, as_white], color_filter="black")
        self.assertEqual((n, g, m), (1, 1, 1))

    def test_player_name_case_insensitive(self):
        e = ChessLogStorageService.make_entry("3x3", "Why1", "why")
        game = self._make_game(entries_per_path={self._WHITE_PATH: [e]})
        self.assertEqual(self._counts([game], player="aLiCe")[:3], (1, 1, 1))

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
        """Full test: N=6, G=5, M=5, S=4.

        g2 (Shallow) and g3 (Shallow Ignored) both count in s — Ignored
        flags count.  g4 (3x3 Vague) and g5 (3x3 Shallow Ignored) likewise.
        g1 (unflagged) does not.
        """
        # Game 1: Alice White, White path unflagged (s=0), Black path excluded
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
        self.assertEqual(m, 5, f"M expected 5, got {m}")
        self.assertEqual(s, 4, f"S expected 4, got {s}")

    def test_player_not_in_game_excluded_from_n(self):
        game = self._make_game(white="Charlie", black="Bob")
        n, g, m, s = self._counts([game], player="Alice")
        self.assertEqual(n, 0)


# ---------------------------------------------------------------------------
# Flagged-count label
# ---------------------------------------------------------------------------

class TestShallowFlagLabel(unittest.TestCase):
    def test_label_is_shallow_vague(self):
        self.assertEqual(SHALLOW_FLAG_LABEL, "Shallow/Vague")

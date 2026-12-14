"""Tests for chess_log_narrative_service.

Monkeypatches AIService.send_message to capture the prompt that was assembled
and to return controlled responses without making live API calls.

Assertions focus on prompt *content* — that the required pieces are present —
and on response *parsing* — that _parse_response always returns empty flags.
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import json as _json
from app.models.database_model import GameData
from app.services.ai_service import AIResult
from app.services.chess_log_storage_service import ChessLogStorageService
from app.services.chess_log_narrative_service import _date_words
from app.services.chess_log_narrative_service import (
    build_prompt,
    build_system_prompt,
    generate_narrative,
    sanitize_narrative_markdown,
    _parse_response,
)
from app.utils.path_resolver import get_app_resource_path as _get_resource_path

# Load real config; pass to build_prompt()/generate_narrative() so assembled
# prompts contain full template text for content-based assertions.
with open(_get_resource_path("app/config/config.json"), "r", encoding="utf-8") as _f:
    _CONFIG = _json.load(_f)

# Module-level aliases from config — preserves existing test assertions that
# reference these names directly without changing every assertion site.
_cl = _CONFIG["prompts"]["chess_log"]
_SYSTEM_PROMPT = _cl["narrative_system"]
_NARRATIVE_STEP = _cl["narrative_step"]
_3X3_STRUCTURE_BLOCK = _cl["narrative_3x3_structure"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_game(
    white: str = "Alice",
    black: str = "Bob",
    date: str = "2025.06.01",
    entries_per_path: dict | None = None,
    notes: str = "",
) -> GameData:
    pgn = (
        f'[Event "Test"]\n'
        f'[Site "?"]\n'
        f'[Date "{date}"]\n'
        f'[Round "?"]\n'
        f'[White "{white}"]\n'
        f'[Black "{black}"]\n'
        f'[Result "*"]\n'
        f'\n1. e4 e5 2. Nf3 Nc6 *\n'
    )
    game = GameData(game_number=1, pgn=pgn, white=white, black=black, date=date)
    if entries_per_path:
        ChessLogStorageService.store_tags(game, entries_per_path)
    if notes:
        from app.services.notes_storage_service import NotesStorageService
        NotesStorageService.store_notes(game, notes)
    return game


def _threex(key: str, why: str = "") -> dict:
    return ChessLogStorageService.make_entry("3x3", key, why)


# ---------------------------------------------------------------------------
# build_prompt — category counts
# ---------------------------------------------------------------------------

class TestBuildPromptCategoryCounts(unittest.TestCase):

    def test_category_count_in_prompt(self):
        game = _make_game(entries_per_path={
            "0": [_threex("Why1"), _threex("Why2"), _threex("Why1")],
        })
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("**3x3**", prompt)
        self.assertIn("  - Why1: 2", prompt)
        self.assertIn("  - Why2: 1", prompt)

    def test_uncategorized_labelled_in_prompt(self):
        game = _make_game(entries_per_path={"0": [_threex("")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("uncategorized", prompt.lower())

    def test_no_moments_produces_no_moments_placeholder(self):
        game = _make_game()  # no moments
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("no moments logged", prompt)


# ---------------------------------------------------------------------------
# build_prompt — why-notes
# ---------------------------------------------------------------------------

class TestBuildPromptWhyNotes(unittest.TestCase):

    def test_why_note_present_in_prompt(self):
        game = _make_game(entries_per_path={
            "0": [_threex("Why1", "I rushed without checking the whole board")],
        })
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("rushed without checking", prompt)

    def test_empty_why_not_in_prompt(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1", "")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertNotIn("C/uncategorized", prompt)
        # The moment is listed by its label, with no answer lines under it.
        self.assertIn("Logged moments:\n1. e4", prompt)
        self.assertNotIn("- [3x3/Why1]", prompt)

    def test_why_note_label_includes_preset_and_cat(self):
        game = _make_game(entries_per_path={
            "0": [_threex("Why2", "I miscounted the tempo")],
        })
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("3x3/Why2", prompt)


# ---------------------------------------------------------------------------
# build_prompt — whole-game notes
# ---------------------------------------------------------------------------

class TestBuildPromptGameNotes(unittest.TestCase):

    def test_game_note_present_in_prompt(self):
        game = _make_game(notes="Played aggressively but missed the counterplay.")
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("aggressively", prompt)

    def test_no_game_notes_shows_placeholder(self):
        game = _make_game()
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        # A game with neither moments nor a note is left out entirely.
        self.assertIn("(no games with logged moments or whole-game notes)", prompt)
        self.assertNotIn("### 2025.06.01", prompt)


# ---------------------------------------------------------------------------
# build_prompt — player filter
# ---------------------------------------------------------------------------

class TestBuildPromptPlayerFilter(unittest.TestCase):

    def test_player_filter_excludes_unrelated_games(self):
        g1 = _make_game(white="Alice", black="Bob",
                        entries_per_path={"0": [_threex("Why1", "note from alice")]})
        g2 = _make_game(white="Carlos", black="Dave",
                        entries_per_path={"0": [_threex("Why2", "note from carlos")]})
        prompt = build_prompt([g1, g2], player="Alice", config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("note from alice", prompt)
        self.assertNotIn("note from carlos", prompt)

    def test_empty_player_includes_all(self):
        g1 = _make_game(white="Alice", black="Bob",
                        entries_per_path={"0": [_threex("Why1", "alice note")]})
        g2 = _make_game(white="Carlos", black="Dave",
                        entries_per_path={"0": [_threex("Why2", "carlos note")]})
        prompt = build_prompt([g1, g2], player="", config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("alice note", prompt)
        self.assertIn("carlos note", prompt)


# ---------------------------------------------------------------------------
# build_prompt — glossary
# ---------------------------------------------------------------------------

class TestBuildPromptHasNoGlossary(unittest.TestCase):

    def test_no_glossary_section_for_any_data(self):
        for entries in ({}, {"0": [_threex("Why1", "text")]}):
            with self.subTest(entries=bool(entries)):
                game = _make_game(entries_per_path=entries)
                prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
                self.assertNotIn("## Glossary", prompt)

    def test_config_has_no_glossary_or_method_note_tables(self):
        self.assertNotIn("narrative_glossaries", _cl)
        self.assertNotIn("narrative_method_notes", _cl)


# ---------------------------------------------------------------------------
# build_prompt — category counts block (no trend bins)
# ---------------------------------------------------------------------------

class TestBuildPromptTrendCounts(unittest.TestCase):

    def test_totals_heading_and_no_trend_line(self):
        games = [
            _make_game(date=d, entries_per_path={"0": [_threex(cat)]})
            for d, cat in [("2025.02.01", "Why1"), ("2025.03.01", "Why2")]
        ]
        prompt = build_prompt(games, config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("## Why-answer totals (all games)", prompt)
        self.assertNotIn("## Category counts by preset", prompt)
        self.assertNotIn("trend data unavailable", prompt)
        self.assertNotIn("Use the calendar label shown", prompt)
        self.assertNotIn("Bin 1", prompt)

    def test_undated_game_does_not_raise_and_still_counts(self):
        game = _make_game(date="????.??.??", entries_per_path={"0": [_threex("Why1")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("**3x3**\n  - Why1: 1", prompt)

    def test_counts_block_text_for_3x3_data(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1", "a"), _threex("Why2", "b")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn(
            "## Why-answer totals (all games)\n\n**3x3**\n  - Why1: 1\n  - Why2: 1\n",
            prompt,
        )


# ---------------------------------------------------------------------------
# build_prompt — note normalization
# ---------------------------------------------------------------------------

class TestBuildPromptNoteNormalization(unittest.TestCase):

    def test_whole_game_note_weight_text_present_and_old_text_gone(self):
        game = _make_game(notes="Played aggressively but missed the counterplay.")
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("Treat them as evidence of equal weight to my Why answers", prompt)
        self.assertNotIn("illustrative color", prompt)

    def test_weight_text_sits_between_heading_and_games(self):
        game = _make_game(notes="Some game note.")
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        heading = prompt.find("## My games, oldest first")
        weight = prompt.find("equal weight")
        span = prompt.find("1 game, from")
        self.assertGreater(weight, heading)
        self.assertGreater(span, weight)


# ---------------------------------------------------------------------------
# build_prompt — system prompt instructions
# ---------------------------------------------------------------------------

class TestSystemPromptInstructions(unittest.TestCase):
    """Tests that key _SYSTEM_PROMPT instructions are present (verbatim phrase checks)."""

    def _get_system_prompt(self) -> str:
        return _SYSTEM_PROMPT

    def test_dated_trend_instruction_present(self):
        sp = self._get_system_prompt()
        self.assertIn("Each game in the data carries its date.", sp)
        self.assertIn("a theme seen in one game is reported as one game", sp)
        self.assertIn("name its game by date and players.", sp)
        self.assertNotIn("calendar labels", sp)
        self.assertNotIn("across bins", sp)

    def test_key_takeaways_section_instruction_present(self):
        sp = self._get_system_prompt()
        self.assertIn("## Patterns & Recurrent Themes", sp)
        self.assertIn("## Tactical Breakdown", sp)
        self.assertIn("## Key Takeaways", sp)
        self.assertIn("must never be dropped", sp)

    def test_system_prompt_declares_three_sections_in_order(self):
        sp = self._get_system_prompt()
        themes_pos = sp.find("## Patterns & Recurrent Themes")
        breakdown_pos = sp.find("## Tactical Breakdown")
        takeaways_pos = sp.find("## Key Takeaways")
        self.assertGreater(themes_pos, -1, "## Patterns & Recurrent Themes not found")
        self.assertGreater(breakdown_pos, -1, "## Tactical Breakdown not found")
        self.assertGreater(takeaways_pos, -1, "## Key Takeaways not found")
        self.assertLess(themes_pos, breakdown_pos, "Themes must precede Breakdown")
        self.assertLess(breakdown_pos, takeaways_pos, "Breakdown must precede Takeaways")

    def test_system_prompt_has_citation_format_rule(self):
        sp = self._get_system_prompt()
        self.assertIn("full move+color pairing", sp)
        self.assertIn("ExamplePlayer vs ExampleOpponent", sp)

    def test_system_prompt_has_quote_density_cap(self):
        sp = self._get_system_prompt()
        self.assertIn("1 to 2", sp)
        self.assertIn("per theme", sp)

    def test_period_listing_instruction_removed(self):
        sp = self._get_system_prompt()
        self.assertNotIn("rote enumeration", sp)
        self.assertNotIn("lifetime", sp.lower())

    def test_quote_cap_covers_whole_game_notes(self):
        self.assertIn(
            "Cap verbatim quotes from the player's why-notes or whole-game notes at 1 to 2",
            self._get_system_prompt(),
        )
        self.assertIn(
            "verbatim quotes from my own why-notes or whole-game notes per theme.",
            _NARRATIVE_STEP,
        )

    def test_prompt_contains_no_bin_n_and_shows_dates(self):
        dates_and_cats = [
            ("2025.06.01", "Why1"), ("2025.07.01", "Why2"),
            ("2025.08.01", "Why3"), ("2025.09.01", "Why4"),
        ]
        games = [
            _make_game(date=d, entries_per_path={"0": [_threex(cat)]})
            for d, cat in dates_and_cats
        ]
        prompt = build_prompt(games, config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertNotIn("Bin 1", prompt)
        self.assertIn("4 games, from June 1, 2025 to September 1, 2025", prompt)


# ---------------------------------------------------------------------------
# build_prompt — narrative instruction
# ---------------------------------------------------------------------------

class TestBuildPromptNarrativeInstruction(unittest.TestCase):

    def test_narrative_step_asks_for_three_sections_in_order(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("## Patterns & Recurrent Themes", prompt)
        self.assertIn("## Tactical Breakdown", prompt)
        self.assertIn("## Key Takeaways", prompt)
        # Headers appear in the correct order
        themes_pos = prompt.find("## Patterns & Recurrent Themes")
        breakdown_pos = prompt.find("## Tactical Breakdown")
        takeaways_pos = prompt.find("## Key Takeaways")
        self.assertLess(themes_pos, breakdown_pos)
        self.assertLess(breakdown_pos, takeaways_pos)
        # Patterns uses bullet format; Key Takeaways uses prose
        self.assertIn("2 to 4 bullets", prompt)
        self.assertIn("1 to 3 short paragraphs", prompt)
        self.assertIn("not a numbered or bulleted list", prompt)
        # Table format cue present
        self.assertIn("| Skill | Observed Issue | Strategic Impact |", prompt)
        # Old two-section header must be gone
        self.assertNotIn("## Narrative Summary", prompt)
        self.assertNotIn("5 to 8 paragraphs", prompt)
        self.assertNotIn("3–5 paragraphs", prompt)
        self.assertNotIn("3 to 5 items", prompt)


# ---------------------------------------------------------------------------
# _parse_response
# ---------------------------------------------------------------------------

class TestParseResponse(unittest.TestCase):

    def test_no_sentinel_returns_full_response_and_empty_flags(self):
        narrative, flags = _parse_response("Great reflection on your games.")
        self.assertEqual(narrative, "Great reflection on your games.")
        self.assertEqual(flags, [])

    def test_parse_response_always_returns_empty_flags(self):
        # Even when the LLM still outputs an "Also flagged" section, flags == []
        response_with_sentinel = (
            "You show progress.\n\n"
            "## Also flagged\n"
            "- 'I blundered' under Blunder: restates the category\n"
        )
        for response in ("Plain narrative.", response_with_sentinel):
            with self.subTest(response=response[:30]):
                _, flags = _parse_response(response)
                self.assertEqual(flags, [])


# ---------------------------------------------------------------------------
# generate_narrative (integration through monkeypatch)
# ---------------------------------------------------------------------------

class TestGenerateNarrative(unittest.TestCase):

    def _game_with_notes(self) -> GameData:
        return _make_game(entries_per_path={
            "0": [_threex("Why1", "I blundered a piece because I stopped calculating")],
            "0.0": [_threex("Why2", "I rushed a pawn push")],
        })

    @patch("app.services.chess_log_narrative_service.AIService")
    def test_success_returns_narrative_and_empty_flags(self, MockAIService):
        response_text = (
            "You have been logging Calculation mistakes frequently.\n\n"
            "## Also flagged\n"
            "- 'I blundered a piece': partially restates the category\n"
        )
        mock_service = MagicMock()
        mock_service.send_message.return_value = AIResult(success=True, text=response_text, error=None, usage=None, model="gpt-4o")
        MockAIService.return_value = mock_service

        result = generate_narrative(
            games=[self._game_with_notes()],
            provider="openai",
            model="gpt-4o",
            api_key="sk-test",
            base_url_override=None,
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )

        self.assertTrue(result.success)
        self.assertIn("Calculation", result.text)
        # Shallow-note flagging removed: flags always empty
        self.assertEqual(result.shallow_flags, [])

    @patch("app.services.chess_log_narrative_service.AIService")
    def test_api_failure_returns_false(self, MockAIService):
        mock_service = MagicMock()
        mock_service.send_message.return_value = AIResult(success=False, text="", error="Connection error", usage=None, model="gpt-4o")
        MockAIService.return_value = mock_service

        result = generate_narrative(
            games=[self._game_with_notes()],
            provider="openai",
            model="gpt-4o",
            api_key="sk-test",
            base_url_override=None,
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )

        self.assertFalse(result.success)
        self.assertIn("Connection error", result.text)
        self.assertEqual(result.shallow_flags, [])

    @patch("app.services.chess_log_narrative_service.AIService")
    def test_prompt_sent_contains_why_note(self, MockAIService):
        mock_service = MagicMock()
        mock_service.send_message.return_value = AIResult(success=True, text="Solid work.", error=None, usage=None, model="gpt-4o")
        MockAIService.return_value = mock_service

        generate_narrative(
            games=[self._game_with_notes()],
            provider="openai",
            model="gpt-4o",
            api_key="sk-test",
            base_url_override=None,
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )

        call_args = mock_service.send_message.call_args
        messages = call_args[1].get("messages") or call_args[0][3]
        user_message = next(m["content"] for m in messages if m["role"] == "user")
        self.assertIn("stopped calculating", user_message)

    @patch("app.services.chess_log_narrative_service.AIService")
    def test_system_prompt_included(self, MockAIService):
        mock_service = MagicMock()
        mock_service.send_message.return_value = AIResult(success=True, text="Good.", error=None, usage=None, model="gpt-4o")
        MockAIService.return_value = mock_service

        generate_narrative(
            games=[self._game_with_notes()],
            provider="openai",
            model="gpt-4o",
            api_key="sk-test",
            base_url_override=None,
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )

        call_args = mock_service.send_message.call_args
        system_prompt = call_args[1].get("system_prompt")
        self.assertIsNotNone(system_prompt)
        self.assertTrue(len(system_prompt) > 0)

    @patch("app.services.chess_log_narrative_service.AIService")
    def test_custom_provider_passes_base_url(self, MockAIService):
        mock_service = MagicMock()
        mock_service.send_message.return_value = AIResult(success=True, text="OK.", error=None, usage=None, model="gpt-4o")
        MockAIService.return_value = mock_service

        generate_narrative(
            games=[self._game_with_notes()],
            provider="custom",
            model="llama3",
            api_key="",
            base_url_override="http://localhost:11434",
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )

        call_args = mock_service.send_message.call_args
        base_url = call_args[1].get("base_url_override")
        self.assertEqual(base_url, "http://localhost:11434")

    def test_no_games_returns_false(self):
        result = generate_narrative(
            games=[],
            provider="openai",
            model="gpt-4o",
            api_key="sk-test",
            base_url_override=None,
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )
        self.assertFalse(result.success)
        self.assertIn("No Chess Log data", result.text)
        self.assertEqual(result.shallow_flags, [])

    @patch("app.services.chess_log_narrative_service.AIService")
    def test_timeout_passed_to_send_message(self, MockAIService):
        mock_service = MagicMock()
        mock_service.send_message.return_value = AIResult(success=True, text="Good work.", error=None, usage=None, model="gpt-4o")
        MockAIService.return_value = mock_service

        generate_narrative(
            games=[self._game_with_notes()],
            provider="openai",
            model="gpt-4o",
            api_key="sk-test",
            base_url_override=None,
            timeout_seconds=120,
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )

        call_kwargs = mock_service.send_message.call_args[1]
        self.assertEqual(call_kwargs.get("timeout_seconds"), 120)

    @patch("app.services.chess_log_narrative_service.AIService")
    def test_token_limit_passed_to_send_message(self, MockAIService):
        mock_service = MagicMock()
        mock_service.send_message.return_value = AIResult(success=True, text="Good work.", error=None, usage=None, model="gpt-4o")
        MockAIService.return_value = mock_service

        generate_narrative(
            games=[self._game_with_notes()],
            provider="openai",
            model="gpt-4o",
            api_key="sk-test",
            base_url_override=None,
            token_limit=4000,
            config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )

        call_kwargs = mock_service.send_message.call_args[1]
        self.assertEqual(call_kwargs.get("token_limit"), 4000)


# ---------------------------------------------------------------------------
# Calendar-label instruction
# ---------------------------------------------------------------------------

class TestCalendarLabelInstruction(unittest.TestCase):

    def test_calendar_label_instruction_removed_from_prompt(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertNotIn('"Bin N"', prompt)
        self.assertNotIn("calendar label", prompt)


# ---------------------------------------------------------------------------
# build_prompt — games block (dates, order, (you), notes, moments)
# ---------------------------------------------------------------------------

_GET_TAGS = ChessLogStorageService.load_resolved_paths
_OLD_FRAMING = "One connected decision follows"


class TestDateWords(unittest.TestCase):

    def test_full_date(self):
        self.assertEqual(_date_words("2026.08.24"), "August 24, 2026")
        self.assertEqual(_date_words("2026.01.09"), "January 9, 2026")

    def test_month_only(self):
        self.assertEqual(_date_words("2026.05.??"), "May 2026")

    def test_year_only(self):
        self.assertEqual(_date_words("2026.??.??"), "2026")

    def test_undated_or_unparseable(self):
        for d in ("????.??.??", "", "garbage", "2026-08-24", "2026.08", None):
            self.assertEqual(_date_words(d), "undated", d)

    def test_out_of_range_parts_are_dropped(self):
        self.assertEqual(_date_words("2026.13.01"), "2026")
        self.assertEqual(_date_words("2026.05.99"), "May 2026")


class TestGamesBlockDatesInWords(unittest.TestCase):

    def _games(self):
        return [
            _make_game(white="Alex Example", black="Y", date="2026.??.??",
                       entries_per_path={"0": [_threex("Why1", "year only")]}),
            _make_game(white="Alex Example", black="M", date="2026.05.??",
                       entries_per_path={"0": [_threex("Why1", "month only")]}),
            _make_game(white="Alex Example", black="F", date="2026.05.20",
                       entries_per_path={"0": [_threex("Why1", "full")]}),
            _make_game(white="Alex Example", black="U", date="????.??.??",
                       entries_per_path={"0": [_threex("Why1", "undated")]}),
        ]

    def _prompt(self, games):
        return build_prompt(games, player="Alex Example", config=_CONFIG, get_tags_for_game=_GET_TAGS)

    def test_each_form_in_header(self):
        prompt = self._prompt(self._games())
        for h in ("### 2026: ", "### May 2026: ", "### May 20, 2026: ", "### undated: "):
            self.assertIn(h, prompt)

    def test_sorting_uses_original_date(self):
        # 2026.??.?? sorts first (month/day count as 0), then 05.??, then 05.20, undated last.
        prompt = self._prompt(self._games())
        order = [prompt.index(t) for t in ("### 2026: ", "### May 2026: ", "### May 20, 2026: ", "### undated: ")]
        self.assertEqual(order, sorted(order))

    def test_span_line_in_words(self):
        self.assertIn("4 games, from 2026 to May 20, 2026 (1 undated)", self._prompt(self._games()))

    def test_no_numeric_date_in_games_block(self):
        prompt = self._prompt(self._games())
        block = prompt[prompt.index("4 games, from"):]
        self.assertNotRegex(block, r"\b\d{4}\.(\d{2}|\?\?)\.(\d{2}|\?\?)\b")


class TestPromptChangesIssue111And87(unittest.TestCase):

    def test_system_prompt_dates_in_words(self):
        sp = _cl["narrative_system"]
        self.assertIn('write dates the way the data gives them, in words, such as "August 24, 2026" or "May 2026". Never write a date as numbers such as 2026.08.24.', sp)
        self.assertNotIn("use real dates or months from the data", sp)

    def test_system_prompt_move_labels_follow_pairing_sentence(self):
        self.assertIn("the player-color pairing every time. Copy each move label exactly as the data gives it, including the move number, piece, square and check sign. Never retype or reconstruct a move.", _cl["narrative_system"])

    def test_step_move_label_sentence_is_last(self):
        self.assertTrue(_cl["narrative_step"].rstrip().endswith("Copy the move label exactly as the data gives it."))

    def test_system_prompt_connecting_takeaway(self):
        sp = _cl["narrative_system"]
        self.assertIn("anchored to at least one specific quote", sp)
        self.assertIn("The first paragraph names the single underlying tendency", sp)
        self.assertIn("If no such tendency is supported, don't force one; start with the strongest specific takeaway instead.", sp)

    def test_step_connecting_takeaway(self):
        st = _cl["narrative_step"]
        self.assertIn("anchored to at least one specific quote", st)
        self.assertIn("The first paragraph names the one underlying tendency in how I think or play that connects several of the themes above, if my notes support one, and says which themes it connects. If no such tendency is supported, don't force one.", st)


class TestGamesBlock(unittest.TestCase):

    def _games(self):
        # Deliberately out of date order.
        return [
            _make_game(white="Alex Example", black="Opp C", date="2026.05.??",
                       entries_per_path={"0": [_threex("Why1", "partial-date moment")]}),
            _make_game(white="Opp A", black="Alex Example", date="2026.01.09",
                       entries_per_path={"0.0": [_threex("Why2", "january moment")]}),
            _make_game(white="Alex Example", black="Opp B", date="????.??.??",
                       entries_per_path={"0": [_threex("Why1", "undated moment")]}),
            _make_game(white="Alex Example", black="Opp D", date="2026.05.20",
                       entries_per_path={"0": [_threex("Why1", "may twentieth moment")]}),
        ]

    def _prompt(self, games, player="Alex Example"):
        return build_prompt(games, player=player, config=_CONFIG, get_tags_for_game=_GET_TAGS)

    def test_span_line_and_order(self):
        prompt = self._prompt(self._games())
        self.assertIn("4 games, from January 9, 2026 to May 20, 2026 (1 undated)", prompt)
        order = [prompt.index(t) for t in (
            "### January 9, 2026", "### May 2026", "### May 20, 2026", "### undated")]
        self.assertEqual(order, sorted(order))

    def test_partial_date_shown_in_words(self):
        self.assertIn("### May 2026: Alex Example (White, you) vs Opp C (Black), *", self._prompt(self._games()))

    def test_all_undated_keeps_original_order(self):
        games = [
            _make_game(white="Alex Example", black="First", date="????.??.??",
                       entries_per_path={"0": [_threex("Why1", "x")]}),
            _make_game(white="Alex Example", black="Second", date="",
                       entries_per_path={"0": [_threex("Why1", "y")]}),
        ]
        prompt = self._prompt(games)
        self.assertIn("2 games (all undated)", prompt)
        self.assertLess(prompt.index("First"), prompt.index("Second"))

    def test_you_marking_follows_the_players_color(self):
        prompt = self._prompt(self._games())
        self.assertIn("Opp A (White) vs Alex Example (Black, you)", prompt)
        self.assertIn("Alex Example (White, you) vs Opp B (Black)", prompt)

    def test_no_you_marking_without_a_player(self):
        prompt = self._prompt(self._games(), player="")
        self.assertNotIn(", you)", prompt)

    def test_note_without_moments_is_sent(self):
        game = _make_game(white="Alex Example", black="Opp", date="2026.02.02",
                          notes="Lost a long endgame without a plan.")
        prompt = self._prompt([game])
        self.assertIn("Whole-game note:\nLost a long endgame without a plan.", prompt)
        self.assertIn("(no logged moments)", prompt)

    def test_moments_without_note(self):
        prompt = self._prompt(self._games()[:1])
        self.assertIn("(no whole-game note)", prompt)
        self.assertIn("Logged moments:\n1. e4\n- [3x3/Why1] partial-date moment", prompt)

    def test_game_with_neither_is_left_out(self):
        games = self._games() + [_make_game(white="Alex Example", black="Empty", date="2026.03.03")]
        prompt = self._prompt(games)
        self.assertNotIn("Empty", prompt)
        self.assertIn("4 games,", prompt)

    def test_opponents_moment_is_excluded(self):
        game = _make_game(white="Alex Example", black="Opp", date="2026.04.04", entries_per_path={
            "0": [_threex("Why1", "mine")],
            "0.0": [_threex("Why2", "opponent side moment")],
        })
        prompt = self._prompt([game])
        self.assertIn("mine", prompt)
        self.assertNotIn("opponent side moment", prompt)

    def test_moments_in_ply_order_with_labels(self):
        game = _make_game(white="Alex Example", black="Opp", date="2026.04.04", entries_per_path={
            "0.0.0": [_threex("Why1", "third ply")],
            "0": [_threex("Why1", "first ply")],
        })
        prompt = self._prompt([game])
        self.assertLess(prompt.index("1. e4"), prompt.index("2. Nf3"))
        self.assertLess(prompt.index("first ply"), prompt.index("third ply"))

    def test_moments_are_separated_by_a_blank_line(self):
        game = _make_game(white="Alex Example", black="Opp", date="2026.04.04", entries_per_path={
            "0": [_threex("Why1", "first ply")],
            "0.0.0": [_threex("Why1", "third ply")],
        })
        self.assertIn("- [3x3/Why1] first ply\n\n2. Nf3\n", self._prompt([game]))

    def test_no_moment_carries_the_old_framing_line(self):
        prompt = self._prompt(self._games())
        self.assertNotIn(_OLD_FRAMING, prompt)
        self.assertNotIn("narrative_3x3_moment_framing", _cl)

    def test_old_prompt_text_is_gone(self):
        prompt = self._prompt(self._games())
        self.assertNotIn("trend data unavailable", prompt)
        self.assertNotIn("illustrative color", prompt)
        self.assertNotIn("My own notes on individual moments", prompt)
        self.assertNotIn("## Whole-game notes", prompt)


class TestPreamblePlaceholderValidation(unittest.TestCase):

    def _validate(self, preamble):
        from unittest.mock import patch
        from app.config import config_loader
        loader = config_loader.ConfigLoader()
        loader._config = {"prompts": {"chess_log": {"narrative_preamble": preamble}}}
        with patch.object(config_loader, "_log_config_error") as logged:
            try:
                loader._validate_prompt_placeholders()
            except SystemExit:
                return logged.call_args[0][0]
        return None

    def test_shipped_preamble_passes(self):
        self.assertIsNone(self._validate(_cl["narrative_preamble"]))

    def test_old_placeholder_set_is_rejected(self):
        msg = self._validate("{glossary_section}{category_counts_block}{why_notes_block}{game_notes_block}")
        self.assertIsNotNone(msg)
        self.assertIn("{games_block}", msg)

    def test_games_block_is_required(self):
        self.assertIsNotNone(self._validate("{glossary_section}{category_counts_block}"))


# ---------------------------------------------------------------------------
# No input cap — all notes reach the prompt
# ---------------------------------------------------------------------------

class TestBuildPromptNoCap(unittest.TestCase):

    def test_all_why_notes_present_beyond_old_cap(self):
        # 50 distinct why-notes exceeds the old _MAX_WHY_NOTES = 40 cap.
        # All must appear in the assembled prompt.
        entries = [_threex("Why1", f"unique why note index {i}") for i in range(50)]
        game = _make_game(entries_per_path={"0": entries})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        for i in range(50):
            self.assertIn(f"unique why note index {i}", prompt,
                          msg=f"Note {i} missing — input cap may still be active")

    def test_all_game_notes_present_beyond_old_cap(self):
        # 12 games each with a distinct game note exceeds old _MAX_GAME_NOTES = 10.
        # All game notes must appear in the assembled prompt.
        games = [
            _make_game(
                date=f"2025.0{(i % 9) + 1}.{(i // 9) * 10 + 1:02d}",
                notes=f"game level note index {i}",
                entries_per_path={"0": [_threex("Why1")]},
            )
            for i in range(12)
        ]
        prompt = build_prompt(games, config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        for i in range(12):
            self.assertIn(f"game level note index {i}", prompt,
                          msg=f"Game note {i} missing — input cap may still be active")


# ---------------------------------------------------------------------------
# Truncation notice — max_tokens with partial text (ai_service layer)
# ---------------------------------------------------------------------------

class TestAnthropicTruncationNotice(unittest.TestCase):
    """_send_anthropic_message appends a visible notice when stop_reason='max_tokens'
    and the response contains partial text content."""

    def _make_anthropic_response(self, text: str, stop_reason: str) -> "MagicMock":
        import json
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b"x"
        mock_response.json.return_value = {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-6",
            "content": [{"type": "text", "text": text}],
            "stop_reason": stop_reason,
            "usage": {"input_tokens": 100, "output_tokens": 2000},
        }
        return mock_response

    @patch("app.services.ai_service.requests.post")
    def test_truncation_notice_appended_when_max_tokens_with_text(self, mock_post):
        from app.services.ai_service import AIService
        mock_post.return_value = self._make_anthropic_response(
            text="You show progress in checks but", stop_reason="max_tokens"
        )
        service = AIService()
        result = service._send_anthropic_message(
            model="claude-sonnet-4-6",
            api_key="sk-test",
            messages=[{"role": "user", "content": "Analyse my games."}],
        )
        self.assertTrue(result.success)
        self.assertIn("You show progress in checks but", result.text)
        self.assertIn("cut off", result.text.lower())
        self.assertIn("token limit", result.text.lower())

    @patch("app.services.ai_service.requests.post")
    def test_no_truncation_notice_on_end_turn(self, mock_post):
        from app.services.ai_service import AIService
        mock_post.return_value = self._make_anthropic_response(
            text="Great work overall.", stop_reason="end_turn"
        )
        service = AIService()
        result = service._send_anthropic_message(
            model="claude-sonnet-4-6",
            api_key="sk-test",
            messages=[{"role": "user", "content": "Analyse my games."}],
        )
        self.assertTrue(result.success)
        self.assertEqual(result.text, "Great work overall.")

    @patch("app.services.ai_service.requests.post")
    def test_error_returned_when_max_tokens_no_text(self, mock_post):
        from app.services.ai_service import AIService
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.content = b"x"
        mock_response.json.return_value = {
            "content": [{"type": "thinking", "thinking": "reasoning..."}],
            "stop_reason": "max_tokens",
        }
        mock_post.return_value = mock_response
        service = AIService()
        result = service._send_anthropic_message(
            model="claude-sonnet-4-6",
            api_key="sk-test",
            messages=[{"role": "user", "content": "Analyse my games."}],
        )
        self.assertFalse(result.success)
        self.assertIn("token limit", (result.error or "").lower())


# ---------------------------------------------------------------------------
# generate_narrative — thinking parameter gating
# ---------------------------------------------------------------------------

class TestGenerateNarrativeThinkingGating(unittest.TestCase):
    """generate_narrative must pass thinking={"type":"disabled"} for next-gen
    models (Sonnet 5, Opus 5) and thinking=None for all others."""

    def _run(self, model: str, game):
        captured = {}

        def fake_send(self_svc, provider, model, api_key, messages,
                      system_prompt=None, token_limit=None,
                      base_url_override=None, timeout_seconds=60,
                      thinking=None):
            from app.services.ai_service import AIResult
            captured["thinking"] = thinking
            return AIResult(
                success=True,
                text="## Narrative Summary\nOK\n\n## Key Takeaways\n- OK",
                error=None, usage=None, model=model,
            )

        with patch("app.services.chess_log_narrative_service.AIService.send_message", fake_send):
            generate_narrative(
                [game],
                provider="anthropic",
                model=model,
                api_key="sk-test",
                base_url_override=None,
                config=_CONFIG,
                get_tags_for_game=ChessLogStorageService.load_resolved_paths,
            )
        return captured.get("thinking")

    def test_sonnet5_disables_thinking(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        self.assertEqual(self._run("claude-sonnet-5", game), {"type": "disabled"})

    def test_opus5_disables_thinking(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        self.assertEqual(self._run("claude-opus-5", game), {"type": "disabled"})

    def test_sonnet46_does_not_disable_thinking(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        self.assertIsNone(self._run("claude-sonnet-4-6", game))

    def test_opus47_does_not_disable_thinking(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        self.assertIsNone(self._run("claude-opus-4-7", game))

    def test_dated_sonnet5_variant_disables_thinking(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        self.assertEqual(self._run("claude-sonnet-5-20260901", game), {"type": "disabled"})


# ---------------------------------------------------------------------------
# 3x3 structural block — content and conditional emission
# ---------------------------------------------------------------------------

class Test3x3StructureBlock(unittest.TestCase):

    def test_3x3_block_appears_when_3x3_data_present(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1", "I saw a threat")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("## Why-note structure — 3x3", prompt)

    def test_3x3_block_contains_exact_studer_questions(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1", "text")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("1. Why did I choose that move?", prompt)
        self.assertIn("2. Why is my move not ideal?", prompt)
        self.assertIn("3. Why is the better move better than my chosen move?", prompt)
        self.assertIn("4. What do I do in the future so this doesn't happen again?", prompt)

    def test_3x3_block_questions_in_order(self):
        game = _make_game(entries_per_path={"0": [_threex("Why2", "text")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        idx1 = prompt.find("1. Why did I choose that move?")
        idx2 = prompt.find("2. Why is my move not ideal?")
        idx3 = prompt.find("3. Why is the better move better than my chosen move?")
        idx4 = prompt.find("4. What do I do in the future so this doesn't happen again?")
        self.assertLess(idx1, idx2)
        self.assertLess(idx2, idx3)
        self.assertLess(idx3, idx4)

    def test_3x3_block_studer_attribution_present(self):
        game = _make_game(entries_per_path={"0": [_threex("Why3", "text")]})
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("GM Noël Studer", prompt)

    def test_3x3_block_absent_when_no_moments(self):
        game = _make_game()
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertNotIn("## Why-note structure — 3x3", prompt)

    def test_3x3_structure_block_constant_matches_questions(self):
        self.assertIn("1. Why did I choose that move?", _3X3_STRUCTURE_BLOCK)
        self.assertIn("2. Why is my move not ideal?", _3X3_STRUCTURE_BLOCK)
        self.assertIn("3. Why is the better move better than my chosen move?", _3X3_STRUCTURE_BLOCK)
        self.assertIn("4. What do I do in the future so this doesn't happen again?", _3X3_STRUCTURE_BLOCK)

    def test_3x3_block_has_no_source_inconsistency_hedging(self):
        self.assertNotIn("three questions", _3X3_STRUCTURE_BLOCK)

    def test_config_3x3_structure_matches_three_by_three_prompts(self):
        from app.utils.chess_log_prompts import THREE_BY_THREE_PROMPTS
        structure_block = _CONFIG["prompts"]["chess_log"]["narrative_3x3_structure"]
        for key, value in THREE_BY_THREE_PROMPTS.items():
            self.assertIn(
                value,
                structure_block,
                f"THREE_BY_THREE_PROMPTS[{key!r}] not found verbatim in "
                "prompts.chess_log.narrative_3x3_structure — edit both together",
            )


# ---------------------------------------------------------------------------
# 3x3 end-to-end prompt-building
# ---------------------------------------------------------------------------

class Test3x3NarrativePromptBuilding(unittest.TestCase):

    def test_3x3_only_game_produces_full_three_section_prompt(self):
        game = _make_game(entries_per_path={
            "0": [
                _threex("Why1", "I saw a discovered attack"),
                _threex("Why2", "It dropped my rook"),
                _threex("Why3", "Nf4 covers both squares"),
                _threex("Why4", "I will slow down and check for pins"),
            ],
        })
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        # Structure block present
        self.assertIn("## Why-note structure — 3x3", prompt)
        # All four answers flow through _format_why_notes
        self.assertIn("I saw a discovered attack", prompt)
        self.assertIn("It dropped my rook", prompt)
        self.assertIn("Nf4 covers both squares", prompt)
        self.assertIn("I will slow down and check for pins", prompt)
        # Three-section narrative instruction present
        self.assertIn("## Patterns & Recurrent Themes", prompt)
        self.assertIn("## Tactical Breakdown", prompt)
        self.assertIn("## Key Takeaways", prompt)

    def test_3x3_game_notes_included_in_prompt(self):
        game = _make_game(
            entries_per_path={"0": [_threex("Why1", "I rushed the attack")]},
            notes="Overall I played too fast in the middlegame.",
        )
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("Overall I played too fast in the middlegame.", prompt)


# ---------------------------------------------------------------------------
# _SYSTEM_PROMPT — Skill column rules
# ---------------------------------------------------------------------------

class TestSystemPromptSkillColumnRules(unittest.TestCase):

    def _get_system_prompt(self) -> str:
        return build_system_prompt(_cl)

    def test_system_prompt_is_the_base_text(self):
        self.assertEqual(self._get_system_prompt(), _SYSTEM_PROMPT.rstrip())

    def test_skill_column_forbids_category_labels(self):
        sp = self._get_system_prompt()
        self.assertIn("Do NOT use the logging method's category letters", sp)
        self.assertNotIn("CLAMP", sp)
        self.assertNotIn("CCT", sp)

    def test_skill_column_requires_generic_concept_labels(self):
        sp = self._get_system_prompt()
        self.assertIn("| Skill | Observed Issue | Strategic Impact |", sp)
        self.assertIn("King Safety", sp)


# ---------------------------------------------------------------------------
# _system_prompt — bullet directive and bold lead-in directive
# ---------------------------------------------------------------------------

class TestBulletAndLeadInDirectives(unittest.TestCase):

    def _sp(self) -> str:
        return _SYSTEM_PROMPT

    def test_patterns_directive_requires_bullet_list(self):
        sp = self._sp()
        self.assertIn("markdown bullet list", sp)
        self.assertIn("2 to 4 bullet", sp)

    def test_patterns_directive_forbids_sub_bullets(self):
        sp = self._sp()
        self.assertIn("Do NOT nest bullets", sp)

    def test_key_takeaways_directive_forbids_bullets(self):
        sp = self._sp()
        self.assertIn("not a numbered or bulleted list", sp)

    def test_patterns_directive_requires_bold_lead_in(self):
        sp = self._sp()
        self.assertIn("bold sentence-fragment lead-in", sp)

    def test_key_takeaways_directive_requires_bold_lead_in(self):
        # Both Patterns AND Key Takeaways should have bold lead-in instructions
        sp = self._sp()
        # Key Takeaways section description
        takeaways_pos = sp.find("Key Takeaways section")
        lead_in_pos = sp.find("bold sentence-fragment lead-in", takeaways_pos)
        self.assertGreater(lead_in_pos, -1, "bold lead-in not found after Key Takeaways directive")


# ---------------------------------------------------------------------------
# Missing config — clear failure, not empty request
# ---------------------------------------------------------------------------

class TestNarrativeMissingConfig(unittest.TestCase):

    def test_generate_narrative_empty_config_returns_failure(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        result = generate_narrative(
            [game],
            provider="anthropic",
            model="claude-sonnet-4-6",
            api_key="sk-test",
            base_url_override=None,
            config={},
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )
        self.assertFalse(result.success)
        self.assertIn("config.json", result.text)

    def test_generate_narrative_none_config_returns_failure(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1")]})
        result = generate_narrative(
            [game],
            provider="anthropic",
            model="claude-sonnet-4-6",
            api_key="sk-test",
            base_url_override=None,
            config=None,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )
        self.assertFalse(result.success)
        self.assertIn("config.json", result.text)


# ---------------------------------------------------------------------------
# sanitize_narrative_markdown
# ---------------------------------------------------------------------------

class TestSanitizeNarrativeMarkdown(unittest.TestCase):

    def test_drops_bare_thematic_break_dashes(self):
        text = "Before.\n\n---\n\nAfter."
        result = sanitize_narrative_markdown(text)
        lines = result.split("\n")
        self.assertNotIn("---", lines)
        self.assertIn("Before.", result)
        self.assertIn("After.", result)

    def test_drops_thematic_break_stars(self):
        text = "A.\n***\nB."
        result = sanitize_narrative_markdown(text)
        self.assertNotIn("***", result)

    def test_drops_thematic_break_underscores(self):
        text = "A.\n___\nB."
        result = sanitize_narrative_markdown(text)
        self.assertNotIn("___", result)

    def test_preserves_surrounding_prose(self):
        text = "Introduction.\n\n---\n\nConclusion."
        result = sanitize_narrative_markdown(text)
        self.assertIn("Introduction.", result)
        self.assertIn("Conclusion.", result)

    def test_preserves_table_separator_row(self):
        text = (
            "| Skill | Observed Issue | Strategic Impact |\n"
            "| --- | --- | --- |\n"
            "| Calculation | Missed fork | Lost material |\n"
        )
        result = sanitize_narrative_markdown(text)
        self.assertIn("| --- | --- | --- |", result)
        self.assertIn("Calculation", result)

    def test_drops_body_row_with_empty_strategic_impact(self):
        text = (
            "| Skill | Observed Issue | Strategic Impact |\n"
            "| --- | --- | --- |\n"
            "| Calculation | Missed fork |  |\n"
            "| King Safety | Neglected king | Exposure |\n"
        )
        result = sanitize_narrative_markdown(text)
        self.assertNotIn("Missed fork", result)
        self.assertIn("Neglected king", result)
        self.assertIn("Exposure", result)

    def test_drops_body_row_with_empty_observed_issue(self):
        text = (
            "| Skill | Observed Issue | Strategic Impact |\n"
            "| --- | --- | --- |\n"
            "| Pawn Structure |  | Lost structure |\n"
        )
        result = sanitize_narrative_markdown(text)
        self.assertNotIn("Lost structure", result)

    def test_preserves_fully_populated_body_rows(self):
        text = (
            "| Skill | Observed Issue | Strategic Impact |\n"
            "| --- | --- | --- |\n"
            "| King Safety | Castle delay | King exposed |\n"
            "| Calculation | Missed tactic | Material lost |\n"
        )
        result = sanitize_narrative_markdown(text)
        self.assertIn("Castle delay", result)
        self.assertIn("Missed tactic", result)


# ---------------------------------------------------------------------------
# Prompt enforcement clauses
# ---------------------------------------------------------------------------

class TestPromptEnforcementClauses(unittest.TestCase):

    def test_system_prompt_forbids_empty_strategic_impact(self):
        self.assertIn("Strategic Impact is empty", _SYSTEM_PROMPT)

    def test_system_prompt_instructs_drop_row_over_blank_cell(self):
        self.assertIn("drop the row", _SYSTEM_PROMPT)

    def test_narrative_step_reinforces_three_column_rule(self):
        self.assertIn("Strategic Impact", _NARRATIVE_STEP)
        self.assertIn("drop the row", _NARRATIVE_STEP)


# ---------------------------------------------------------------------------
# Orphan exclusion (test 18)
# ---------------------------------------------------------------------------

class TestBuildPromptExcludesOrphans(unittest.TestCase):
    """build_prompt uses load_resolved_paths — why-notes from orphan entries must
    not appear in the assembled prompt."""

    def test_build_prompt_excludes_orphan_why_notes(self):
        """A game with one resolvable entry (why='real note') and one orphan entry
        (why='ghost note') must produce a prompt containing 'real note' but not
        'ghost note'."""
        game = _make_game(
            entries_per_path={
                "0":     [_threex("Why1", "real note")],
                "99999": [_threex("Why4", "ghost note")],   # orphan
            },
        )
        prompt = build_prompt([game], config=_CONFIG, get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        self.assertIn("real note", prompt)
        self.assertNotIn("ghost note", prompt)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# A 3x3 prompt never names another method
# ---------------------------------------------------------------------------

_OTHER_METHOD_TERMS = ["CLAMP", "CCT", "Loose Pieces", "Alignments", "Mobility Restrictions", "Passed Pawns"]


class TestPromptsNameOnly3x3(unittest.TestCase):

    def test_prompts_do_not_name_another_method(self):
        game = _make_game(entries_per_path={"0": [_threex("Why1", "wanted to develop")]})
        user = build_prompt(
            [game], config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths,
        )
        with patch("app.services.chess_log_narrative_service.AIService") as MockAIService:
            service = MagicMock()
            service.send_message.return_value = AIResult(
                success=True, text="ok", error=None, usage=None, model="gpt-4o")
            MockAIService.return_value = service
            generate_narrative(
                games=[game], provider="openai", model="gpt-4o", api_key="k",
                base_url_override=None, config=_CONFIG,
                get_tags_for_game=ChessLogStorageService.load_resolved_paths,
            )
            system = service.send_message.call_args[1]["system_prompt"]
        for term in _OTHER_METHOD_TERMS:
            self.assertNotIn(term, system, f"{term!r} in system prompt")
            self.assertNotIn(term, user, f"{term!r} in user prompt")

    def test_every_config_prompt_is_free_of_other_methods(self):
        def strings(node):
            if isinstance(node, str):
                yield node
            elif isinstance(node, dict):
                for v in node.values():
                    yield from strings(v)

        for key, value in _cl.items():
            for text in strings(value):
                for term in ("CLAMP", "CCT"):
                    self.assertNotIn(term, text, f"prompts.chess_log.{key} names {term}")


# ---------------------------------------------------------------------------
# Wording — prompts say "logged", never "tagged"
# ---------------------------------------------------------------------------

class TestPromptsSayLoggedNotTagged(unittest.TestCase):

    _TAG_WORD = r"\btag(?:s|ged|ging)?\b"

    def test_built_prompts_contain_no_tag_wording(self):
        import re
        game = _make_game(entries_per_path={
            "0": [_threex("Why1", "missed a check")],
            "0.0": [_threex("Why2", "missed a check")],
            "0.0.0": [_threex("Why1", "wanted to develop")],
        })
        user = build_prompt(
            [game], config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        system = build_system_prompt(_cl)
        empty = build_prompt(
            [_make_game()], config=_CONFIG,
            get_tags_for_game=ChessLogStorageService.load_resolved_paths)
        for name, text in (("system", system), ("user", user), ("empty", empty)):
            self.assertIsNone(
                re.search(self._TAG_WORD, text, re.IGNORECASE),
                f"{name} prompt still uses tag wording")

    def test_every_narrative_and_check_logs_prompt_in_config_is_free_of_tag_wording(self):
        import re

        def strings(node):
            if isinstance(node, str):
                yield node
            elif isinstance(node, dict):
                for v in node.values():
                    yield from strings(v)

        for key, value in _cl.items():
            for text in strings(value):
                self.assertIsNone(
                    re.search(self._TAG_WORD, text, re.IGNORECASE),
                    f"prompts.chess_log.{key} still uses tag wording")

"""Tests for chess_log_shallow_service: the 3x3 classifier and build_notes().

Covers:
- Reply parsing: four independent verdicts per note, decoration tolerance, glued
  replies, duplicate and missing indices, partial replies and the retry.
- API failure: success=False, all indices unparsed.
- Token budget sized from the note count.
- build_notes: which moments are sent, how Ignore is honoured.
"""

from __future__ import annotations

import json as _json
import unittest
from typing import List, Tuple
from unittest.mock import MagicMock, patch

from app.models.database_model import GameData as _GameData
from app.utils.path_resolver import get_app_resource_path as _get_resource_path

with open(_get_resource_path("app/config/config.json"), "r", encoding="utf-8") as _f:
    _CONFIG = _json.load(_f)

# Shared GameData object used as identity key in the classifier tests.
_GAME = _GameData(game_number=1)


def _mock_anthropic_response(text: str, include_usage: bool = True) -> MagicMock:
    mock = MagicMock()
    mock.status_code = 200
    mock.content = b"x"
    # Use side_effect so each call returns a fresh dict — the AIService debug path
    # does a shallow copy and then mutates item["text"] in place; a shared
    # return_value dict would be corrupted on the second json() call.
    def _make_body():
        body = {
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
        }
        if include_usage:
            body["usage"] = {"input_tokens": 100, "output_tokens": 50}
        return body
    mock.json.side_effect = _make_body
    return mock


def _mock_anthropic_error(status: int, message: str) -> MagicMock:
    mock = MagicMock()
    mock.status_code = status
    mock.content = b"x"
    mock.json.return_value = {"error": {"message": message}}
    return mock


# ---------------------------------------------------------------------------
# 3x3 classifier — helpers
# ---------------------------------------------------------------------------

def _make_notes_3x3(
    why_tuples: list,
    game_number: int = 1,
) -> list:
    """Build 3x3 note list: [(idx, game, pk, "3x3", why1, why2, why3, why4), ...]."""
    return [
        (i, _GAME, f"path/{i}", "3x3", w1, w2, w3, w4)
        for i, (w1, w2, w3, w4) in enumerate(why_tuples)
    ]


# ---------------------------------------------------------------------------
# 3x3 classifier — reply parsing (new 4-field WHY1/WHY2/WHY3/LESSON format)
# ---------------------------------------------------------------------------

class TestClassifyNotes3x3ReplyParsing(unittest.TestCase):
    """classify_notes_3x3() parses WHY1=X WHY2=X WHY3=X LESSON=Y lines correctly."""

    @patch("app.services.ai_service.requests.post")
    def test_clean_specific_real_no_flags(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("I wanted to activate my rook.", "Rook was hanging.", "Re1 defends.", "Check rook safety.")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        # SPECIFIC → not shallow; REAL → not vague
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why2"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why3"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_clean_generic_filler_flags_all_whys_and_vague(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=GENERIC WHY2=GENERIC WHY3=GENERIC LESSON=FILLER"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("I thought it was a good move.", "My knight was attacked.", "Nd5 forks the queen.", "Be more careful.")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertIn((_GAME, "path/0", "3x3", "Why2"), result.shallow_keys)
        self.assertIn((_GAME, "path/0", "3x3", "Why3"), result.shallow_keys)
        self.assertIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_specific_filler_only_vague_no_shallow(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("I wanted to trade queens.", "My queen was exposed.", "Qd1 retreats safely.", "Play better.")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        # SPECIFIC → no shallow keys
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why2"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why3"), result.shallow_keys)
        # FILLER → vague
        self.assertIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_prose_preamble_skipped(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "Here are the verdicts:\n\n"
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
            "1: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER\n"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([
            ("Active rook.", "Hanging.", "Re1.", "Check safety."),
            ("Good move.", "Attacked.", "Nd5.", "Be careful."),
        ])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        # Note 0: all SPECIFIC+REAL → no flags
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)
        # Note 1: WHY1=GENERIC → shallow on Why1; LESSON=FILLER → vague on Why4
        self.assertIn((_GAME, "path/1", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/1", "3x3", "Why2"), result.shallow_keys)
        self.assertIn((_GAME, "path/1", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_malformed_why1_unparsed(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=WRONG WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_malformed_lesson_unparsed(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=WRONG"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_missing_lesson_part_unparsed(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_old_two_field_format_unparsed(self, mock_post):
        """Old INTENT=X LESSON=Y format (3 fields) is rejected by the 4-field regex."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: INTENT=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_three_why_fields_without_lesson_unparsed(self, mock_post):
        """Three WHY fields but no LESSON= part → unparsed."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_missing_why1_field_unparsed(self, mock_post):
        """WHY2/WHY3/LESSON present but WHY1 missing → unparsed."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_out_of_order_fields_parsed(self, mock_post):
        """Fields in any order (LESSON before WHY3) → now parsed by tolerant parser."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC LESSON=REAL WHY2=SPECIFIC WHY3=SPECIFIC"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    # B1 — tolerant parser: additional failure shapes now accepted ------------

    @patch("app.services.ai_service.requests.post")
    def test_comma_separated_fields_parsed(self, mock_post):
        """Comma-separated fields are accepted by the tolerant parser."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC, WHY2=GENERIC, WHY3=SPECIFIC, LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why2"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_semicolon_separated_fields_parsed(self, mock_post):
        """Semicolon-separated fields are accepted by the tolerant parser."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=GENERIC; WHY2=SPECIFIC; WHY3=SPECIFIC; LESSON=FILLER"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_pipe_separated_fields_parsed(self, mock_post):
        """Pipe-separated fields (markdown table shape) are accepted."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC | WHY2=GENERIC | WHY3=SPECIFIC | LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why2"), result.shallow_keys)

    @patch("app.services.ai_service.requests.post")
    def test_bold_wrapped_values_parsed(self, mock_post):
        """Bold-wrapped values (**SPECIFIC**) are accepted by the tolerant parser."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=**SPECIFIC** WHY2=**GENERIC** WHY3=**SPECIFIC** LESSON=**REAL**"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why2"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_lesson_first_all_fields_present_parsed(self, mock_post):
        """LESSON appearing first (before WHY1) is now accepted."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: LESSON=FILLER WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    # B1 — negative tests: missing field, duplicate field ----------------------

    @patch("app.services.ai_service.requests.post")
    def test_missing_why2_field_unparsed(self, mock_post):
        """WHY1, WHY3, LESSON present but WHY2 missing → unparsed (no guessing)."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_duplicate_field_unparsed(self, mock_post):
        """WHY1 appearing twice → duplicate → unparsed (no guessing)."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (0,))

    @patch("app.services.ai_service.requests.post")
    def test_mixed_case_accepted(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: why1=specific why2=specific why3=specific lesson=real"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)

    @patch("app.services.ai_service.requests.post")
    def test_prose_mid_sentence_verdict_rejected(self, mock_post):
        """A verdict embedded in mid-sentence prose is not parsed as an index verdict."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "The WHY1=SPECIFIC choice was wrong and the LESSON=REAL is obvious.\n"
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        # SPECIFIC → no shallow keys; REAL → no vague
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_missing_config_returns_failure(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, {}, 30)
        self.assertFalse(result.success)
        self.assertIn("config.json", result.error)

# ---------------------------------------------------------------------------
# 3x3 classifier — combining rule: per-cat, no cross-answer rescue
# ---------------------------------------------------------------------------

class TestClassifyNotes3x3CombiningRule(unittest.TestCase):
    """Per-answer combining: GENERIC→shallow on that Why; FILLER→vague on Why4; no rescue."""

    # (why1, why2, why3, lesson, expect_shallow_cats, expect_vague)
    _CELLS = [
        ("SPECIFIC", "SPECIFIC", "SPECIFIC", "REAL",   [],                         False),
        ("GENERIC",  "SPECIFIC", "SPECIFIC", "REAL",   ["Why1"],                   False),
        ("SPECIFIC", "GENERIC",  "SPECIFIC", "REAL",   ["Why2"],                   False),
        ("SPECIFIC", "SPECIFIC", "GENERIC",  "REAL",   ["Why3"],                   False),
        ("SPECIFIC", "SPECIFIC", "SPECIFIC", "FILLER", [],                         True),
        ("GENERIC",  "GENERIC",  "GENERIC",  "FILLER", ["Why1", "Why2", "Why3"],   True),
        ("BLANK",    "BLANK",    "BLANK",    "BLANK",  [],                         False),
        ("GENERIC",  "BLANK",    "SPECIFIC", "REAL",   ["Why1"],                   False),
        ("SPECIFIC", "BLANK",    "GENERIC",  "FILLER", ["Why3"],                   True),
    ]

    @patch("app.services.ai_service.requests.post")
    def test_all_cells(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "\n".join(
            f"{i}: WHY1={w1} WHY2={w2} WHY3={w3} LESSON={lsn}"
            for i, (w1, w2, w3, lsn, _sc, _sv) in enumerate(self._CELLS)
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("w1", "w2", "w3", "w4")] * len(self._CELLS))
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        for i, (w1, w2, w3, lsn, exp_shallow_cats, exp_vague) in enumerate(self._CELLS):
            gn, pk = _GAME, f"path/{i}"
            label = f"idx {i} ({w1},{w2},{w3},{lsn})"
            for cat in ("Why1", "Why2", "Why3"):
                key = (gn, pk, "3x3", cat)
                if cat in exp_shallow_cats:
                    self.assertIn(key, result.shallow_keys, f"{label} {cat} should be shallow")
                else:
                    self.assertNotIn(key, result.shallow_keys, f"{label} {cat} should not be shallow")
            vague_key = (gn, pk, "3x3", "Why4")
            if exp_vague:
                self.assertIn(vague_key, result.vague_keys, f"{label} Why4 should be vague")
            else:
                self.assertNotIn(vague_key, result.vague_keys, f"{label} Why4 should not be vague")

    @patch("app.services.ai_service.requests.post")
    def test_generic_why1_real_lesson_no_rescue(self, mock_post):
        """REAL lesson does NOT rescue a GENERIC Why1 — per-answer, no cross-rescue."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys,
                      "GENERIC Why1 is shallow even when lesson is REAL")
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_specific_why1_filler_lesson_no_taint(self, mock_post):
        """FILLER lesson does NOT taint a SPECIFIC Why1 — per-answer, no cross-taint."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys,
                         "SPECIFIC Why1 is not shallow even when lesson is FILLER")
        self.assertIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_blank_why_not_shallow(self, mock_post):
        """BLANK Why answer is NOT flagged as shallow (only GENERIC triggers shallow)."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = "0: WHY1=BLANK WHY2=BLANK WHY3=BLANK LESSON=BLANK"
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("", "", "", "")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why2"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why3"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)


# ---------------------------------------------------------------------------
# 3x3 classifier — partial reply, failure, token budget
# ---------------------------------------------------------------------------

class TestClassifyNotes3x3PartialReply(unittest.TestCase):
    """Some indices parsed, others missing → unparsed_indices correct."""

    @patch("app.services.ai_service.requests.post")
    def test_partial_reply_missing_index_reported(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        # Three notes but reply only covers indices 0 and 2
        reply = (
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
            "2: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
        )
        # Empty response for the retry so note 1 stays unparsed.
        mock_post.side_effect = [_mock_anthropic_response(reply), _mock_anthropic_response("")]
        notes = _make_notes_3x3([("a", "b", "c", "d")] * 3)
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (1,))
        self.assertNotIn((_GAME, "path/1", "3x3", "Why1"), result.shallow_keys)
        self.assertIn((_GAME, "path/2", "3x3", "Why1"), result.shallow_keys)

    @patch("app.services.ai_service.requests.post")
    def test_partial_reply_out_of_range_index_ignored(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "0: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
            "99: WHY1=GENERIC WHY2=GENERIC WHY3=GENERIC LESSON=FILLER\n"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertEqual(len(result.shallow_keys), 1)


class TestClassifyNotes3x3Failure(unittest.TestCase):
    """API failure returns success=False with all indices in unparsed_indices."""

    @patch("app.services.ai_service.requests.post")
    def test_api_error_success_false_all_unparsed(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_error(500, "Internal Server Error")
        notes = _make_notes_3x3([("a", "b", "c", "d"), ("e", "f", "g", "h")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertFalse(result.success)
        self.assertEqual(result.unparsed_indices, (0, 1))
        self.assertEqual(len(result.shallow_keys), 0)
        self.assertEqual(len(result.vague_keys), 0)


_OK_REPLY = "{i}: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
_WHYS = ("a", "b", "c", "d")


class TestClassifyNotes3x3EmptyReply(unittest.TestCase):
    """An empty or whitespace-only reply marks all indices as unparsed."""

    @patch("app.services.ai_service.requests.post")
    def test_empty_reply_all_unparsed(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_response("")
        result = classify_notes_3x3(_make_notes_3x3([_WHYS] * 3), "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertFalse(result.success)
        self.assertEqual(result.unparsed_indices, (0, 1, 2))
        self.assertEqual(len(result.shallow_keys), 0)

    @patch("app.services.ai_service.requests.post")
    def test_whitespace_only_reply_all_unparsed(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_response("   \n\n  \n")
        result = classify_notes_3x3(_make_notes_3x3([_WHYS]), "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertFalse(result.success)
        self.assertEqual(result.unparsed_indices, (0,))


class TestClassifyNotes3x3NetworkFailure(unittest.TestCase):

    @patch("app.services.ai_service.requests.post")
    def test_network_error_success_false(self, mock_post):
        import requests as req_lib
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.side_effect = req_lib.exceptions.ConnectionError("connection refused")
        result = classify_notes_3x3(_make_notes_3x3([_WHYS]), "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertFalse(result.success)
        self.assertEqual(result.unparsed_indices, (0,))
        self.assertEqual(len(result.shallow_keys), 0)
        self.assertEqual(len(result.vague_keys), 0)


class TestClassifyNotes3x3UsageReporting(unittest.TestCase):

    @patch("app.services.ai_service.requests.post")
    def test_usage_reported_true_when_present(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_response(_OK_REPLY.format(i=0), include_usage=True)
        result = classify_notes_3x3(_make_notes_3x3([_WHYS]), "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertTrue(result.usage.reported)
        self.assertEqual((result.usage.input_tokens, result.usage.output_tokens), (100, 50))

    @patch("app.services.ai_service.requests.post")
    def test_usage_reported_false_when_absent(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_response(
            "0: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL", include_usage=False)
        result = classify_notes_3x3(_make_notes_3x3([_WHYS]), "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertFalse(result.usage.reported)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)


class TestClassifyNotes3x3ThinkingDisabled(unittest.TestCase):

    @patch("app.services.ai_service.requests.post")
    def test_sonnet_5_sends_thinking_disabled(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_response(_OK_REPLY.format(i=0))
        classify_notes_3x3(_make_notes_3x3([_WHYS]), "anthropic", "claude-sonnet-5-20251101", "sk-test", None, _CONFIG, 30)
        _, kwargs = mock_post.call_args
        self.assertEqual((kwargs.get("json") or {}).get("thinking"), {"type": "disabled"})

    @patch("app.services.ai_service.requests.post")
    def test_fable_5_no_thinking_param(self, mock_post):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_response(_OK_REPLY.format(i=0))
        classify_notes_3x3(_make_notes_3x3([_WHYS]), "anthropic", "claude-fable-5-1", "sk-test", None, _CONFIG, 30)
        _, kwargs = mock_post.call_args
        self.assertNotIn("thinking", kwargs.get("json") or {})


class TestClassifyNotes3x3MissingConfig(unittest.TestCase):

    def test_empty_config_returns_failure(self):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        result = classify_notes_3x3(_make_notes_3x3([_WHYS, _WHYS]), "anthropic", "claude-sonnet-4-6", "sk-test", None, {}, 30)
        self.assertFalse(result.success)
        self.assertIn("config.json", result.error)
        self.assertEqual(len(result.shallow_keys), 0)

    def test_none_config_returns_failure(self):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        result = classify_notes_3x3(_make_notes_3x3([_WHYS]), "anthropic", "claude-sonnet-4-6", "sk-test", None, None, 30)
        self.assertFalse(result.success)
        self.assertIn("config.json", result.error)


class TestClassifyNotes3x3DiagnosticLogging(unittest.TestCase):
    """Error/debug logging on parse failure carries the diagnostics and never the API key."""

    def _run(self, mock_post, replies, notes, key="sk-test"):
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.side_effect = [_mock_anthropic_response(r) for r in replies]
        logger = MagicMock()
        with patch("app.services.chess_log_shallow_service.LoggingService.get_instance", return_value=logger):
            result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", key, None, _CONFIG, 30)
        return result, logger

    @patch("app.services.ai_service.requests.post")
    def test_all_fail_logs_error_with_full_metadata(self, mock_post):
        result, logger = self._run(mock_post, ["no verdicts here at all", ""], _make_notes_3x3([_WHYS, _WHYS]))
        self.assertEqual(len(result.unparsed_indices), 2)
        logger.error.assert_called_once()
        logger.warning.assert_not_called()
        msg = logger.error.call_args.args[0]
        for part in ("no verdicts here at all", "claude-sonnet-4-6", "stop_reason", "max_tokens",
                     "input_tokens", "output_tokens", "block_count", "block_types"):
            self.assertIn(part, msg)

    @patch("app.services.ai_service.requests.post")
    def test_log_message_contains_no_api_key_substring(self, mock_post):
        key = "sk-TESTKEY-SHOULDNOTAPPEAR"
        _, logger = self._run(mock_post, ["no verdicts here", ""], _make_notes_3x3([_WHYS]), key=key)
        logger.error.assert_called_once()
        self.assertNotIn(key, logger.error.call_args.args[0])

    @patch("app.services.ai_service.requests.post")
    def test_partial_fail_logs_debug_not_warning(self, mock_post):
        result, logger = self._run(mock_post, [_OK_REPLY.format(i=0), ""], _make_notes_3x3([_WHYS, _WHYS]))
        self.assertEqual(result.unparsed_indices, (1,))
        self.assertGreaterEqual(logger.debug.call_count, 1)
        logger.warning.assert_not_called()
        self.assertTrue(any("parsed" in str(c) for c in logger.debug.call_args_list))


class TestClassifyNotes3x3TokenBudget(unittest.TestCase):
    """classify_notes_3x3 uses per_note=90 for a larger token budget."""

    @patch("app.services.ai_service.requests.post")
    def test_3x3_token_budget_uses_90_per_note(self, mock_post):
        """50 notes → token_limit = max(2000, 50*90+500) = 5000."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        replies = "\n".join(
            f"{i}: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
            for i in range(50)
        )
        mock_post.return_value = _mock_anthropic_response(replies)
        notes = _make_notes_3x3([("a", "b", "c", "d")] * 50)
        classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        _, kwargs = mock_post.call_args
        payload = kwargs.get("json") or {}
        self.assertEqual(payload.get("max_tokens"), 5000)

    @patch("app.services.ai_service.requests.post")
    def test_3x3_small_library_respects_floor(self, mock_post):
        """1 note → token_limit = max(2000, 1*90+500) = 2000 (floor)."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        mock_post.return_value = _mock_anthropic_response(
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        )
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        _, kwargs = mock_post.call_args
        payload = kwargs.get("json") or {}
        self.assertEqual(payload.get("max_tokens"), 2000)


# ---------------------------------------------------------------------------
# 3x3 classifier — glued reply blocks
# ---------------------------------------------------------------------------

class TestClassifyNotes3x3GluedReplies(unittest.TestCase):
    """Glued 3x3 reply blocks (no newline between verdicts) must be handled."""

    @patch("app.services.ai_service.requests.post")
    def test_glued_real_verdict_followed_by_next_index(self, mock_post):
        """'REAL1:' glued reply: both indices parsed after preprocessing."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
            "1: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d"), ("e", "f", "g", "h")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (),
                         f"Unparsed: {result.unparsed_indices}; glued reply must be split")
        # Note 0: all SPECIFIC+REAL → no flags
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys)
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys)
        # Note 1: WHY1=GENERIC → shallow on Why1; FILLER → vague on Why4
        self.assertIn((_GAME, "path/1", "3x3", "Why1"), result.shallow_keys)
        self.assertIn((_GAME, "path/1", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_glued_filler_verdict_followed_by_next_index(self, mock_post):
        """'FILLER1:' glued reply: both indices parsed."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "0: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER"
            "1: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d"), ("e", "f", "g", "h")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (),
                         f"Unparsed: {result.unparsed_indices}")

    @patch("app.services.ai_service.requests.post")
    def test_glued_blank_verdict_followed_by_next_index(self, mock_post):
        """'BLANK1:' glued reply: both indices parsed."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "0: WHY1=BLANK WHY2=BLANK WHY3=BLANK LESSON=BLANK"
            "1: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d"), ("e", "f", "g", "h")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (),
                         f"Unparsed: {result.unparsed_indices}")

    @patch("app.services.ai_service.requests.post")
    def test_glued_specific_verdict_followed_by_next_index(self, mock_post):
        """'SPECIFIC1:' glued reply: preprocessing splits on SPECIFIC too."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
            "1: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d"), ("e", "f", "g", "h")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (),
                         f"Unparsed: {result.unparsed_indices}")


# ---------------------------------------------------------------------------
# 3x3 classifier — duplicate indices
# ---------------------------------------------------------------------------

class TestClassifyNotes3x3DuplicateIndices(unittest.TestCase):
    """Duplicate indices in 3x3 replies — last wins."""

    @patch("app.services.ai_service.requests.post")
    def test_duplicate_index_last_verdict_wins(self, mock_post):
        """Last verdict wins: first GENERIC+FILLER then SPECIFIC+REAL → no flags."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "0: WHY1=GENERIC WHY2=GENERIC WHY3=GENERIC LESSON=FILLER\n"
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertNotIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys,
                         "last verdict SPECIFIC → not shallow")
        self.assertNotIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys,
                         "last verdict REAL → not vague")

    @patch("app.services.ai_service.requests.post")
    def test_duplicate_index_last_verdict_wins_reversed(self, mock_post):
        """Reversed order: first SPECIFIC+REAL, second GENERIC+FILLER → flags on all."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        reply = (
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
            "0: WHY1=GENERIC WHY2=GENERIC WHY3=GENERIC LESSON=FILLER\n"
        )
        mock_post.return_value = _mock_anthropic_response(reply)
        notes = _make_notes_3x3([("a", "b", "c", "d")])
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys,
                      "last verdict GENERIC → shallow")
        self.assertIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys,
                      "last verdict FILLER → vague")

# ---------------------------------------------------------------------------
# B2 — retry on partial failure
# ---------------------------------------------------------------------------

class TestRetryOnPartialFailure(unittest.TestCase):
    """classify_notes_3x3 retries once on partial parse failure."""

    @patch("app.services.ai_service.requests.post")
    def test_3x3_retry_resolves_all(self, mock_post):
        """3x3 first call leaves 1 unparsed; retry resolves it → 0 unparsed."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        first_reply = (
            "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
            "2: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER\n"
        )
        retry_reply = "0: WHY1=SPECIFIC WHY2=GENERIC WHY3=SPECIFIC LESSON=REAL\n"
        mock_post.side_effect = [
            _mock_anthropic_response(first_reply),
            _mock_anthropic_response(retry_reply),
        ]
        notes = _make_notes_3x3([("a", "b", "c", "d")] * 3)
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, ())
        # note 1 resolved in retry with WHY2=GENERIC
        self.assertIn((_GAME, "path/1", "3x3", "Why2"), result.shallow_keys)
        # note 2 from first call with WHY1=GENERIC, LESSON=FILLER
        self.assertIn((_GAME, "path/2", "3x3", "Why1"), result.shallow_keys)
        self.assertIn((_GAME, "path/2", "3x3", "Why4"), result.vague_keys)

    @patch("app.services.ai_service.requests.post")
    def test_3x3_retry_leaves_some_unparsed(self, mock_post):
        """3x3 retry resolves 1 of 2 unparsed → 1 still unparsed after retry."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        first_reply = "0: WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
        # Retry receives notes 1 and 2 as indices 0 and 1.
        # Only index 0 (orig note 1) parsed; orig note 2 stays unparsed.
        retry_reply = "0: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL\n"
        mock_post.side_effect = [
            _mock_anthropic_response(first_reply),
            _mock_anthropic_response(retry_reply),
        ]
        notes = _make_notes_3x3([("a", "b", "c", "d")] * 3)
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertEqual(result.unparsed_indices, (2,))
        self.assertIn((_GAME, "path/1", "3x3", "Why1"), result.shallow_keys)

    @patch("app.services.ai_service.requests.post")
    def test_3x3_failed_retry_does_not_affect_first_call_results(self, mock_post):
        """A failed 3x3 retry must not discard notes judged by the first call."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        import requests as req_lib
        first_reply = "0: WHY1=GENERIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=FILLER\n"
        mock_post.side_effect = [
            _mock_anthropic_response(first_reply),
            req_lib.exceptions.ConnectionError("retry failed"),
        ]
        notes = _make_notes_3x3([("a", "b", "c", "d")] * 2)
        result = classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(result.success)
        self.assertIn((_GAME, "path/0", "3x3", "Why1"), result.shallow_keys,
                      "First-call shallow keys must survive a failed retry")
        self.assertIn((_GAME, "path/0", "3x3", "Why4"), result.vague_keys,
                      "First-call vague keys must survive a failed retry")
        self.assertEqual(result.unparsed_indices, (1,))

    @patch("app.services.ai_service.requests.post")
    def test_no_retry_when_all_parsed(self, mock_post):
        """When every note parses on the first call, no retry is made."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        full = "WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.return_value = _mock_anthropic_response(f"0: {full}\n1: {full}\n")
        notes = _make_notes_3x3([("a", "b", "c", "d")] * 2)
        classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertEqual(mock_post.call_count, 1, "No retry when all notes parse")

    @patch("app.services.ai_service.requests.post")
    def test_retry_logs_at_info(self, mock_post):
        """Retry triggers an INFO-level log with note counts."""
        from app.services.chess_log_shallow_service import classify_notes_3x3
        full = "WHY1=SPECIFIC WHY2=SPECIFIC WHY3=SPECIFIC LESSON=REAL"
        mock_post.side_effect = [
            _mock_anthropic_response(f"0: {full}\n"),   # note 1 unparsed → triggers retry
            _mock_anthropic_response(f"0: {full}\n"),
        ]
        notes = _make_notes_3x3([("a", "b", "c", "d")] * 2)
        mock_logger = MagicMock()
        with patch(
            "app.services.chess_log_shallow_service.LoggingService.get_instance",
            return_value=mock_logger,
        ):
            classify_notes_3x3(notes, "anthropic", "claude-sonnet-4-6", "sk-test", None, _CONFIG, 30)
        self.assertTrue(mock_logger.info.called, "Retry must log at INFO level")
        all_info_msgs = [c.args[0] for c in mock_logger.info.call_args_list]
        self.assertTrue(
            any("retry" in m.lower() for m in all_info_msgs),
            f"At least one INFO log must mention 'retry'; got: {all_info_msgs}",
        )


class _FakeGame:
    """Minimal stand-in for GameData — only ``game_number`` is read."""

    def __init__(self, game_number: int) -> None:
        self.game_number = game_number


def _entry(preset: str, cat: str, why: str, *, ignore: bool = False, hash_: str = None) -> dict:
    e = {"preset": preset, "cat": cat, "why": why, "ignore_shallow": ignore}
    if hash_ is not None:
        e["ignore_text_hash"] = hash_
    return e


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TestBuildNotes3x3(unittest.TestCase):

    def test_blank_only_moment_is_skipped(self):
        """A 3x3 moment with all four Whys blank → not emitted."""
        from app.services.chess_log_shallow_service import build_notes
        game = _FakeGame(1)
        tags = {
            "0.0": [
                _entry("3x3", "Why1", ""),
                _entry("3x3", "Why2", "   "),
                _entry("3x3", "Why3", ""),
                _entry("3x3", "Why4", ""),
            ]
        }
        three, _ = build_notes([game], lambda g: tags)
        self.assertEqual(three, [])

    def test_all_non_blank_ignored_moment_is_skipped(self):
        """Moment skipped when every non-blank answer has an honoured ignore."""
        from app.services.chess_log_shallow_service import build_notes
        game = _FakeGame(1)
        tags = {
            "0.0": [
                _entry("3x3", "Why1", "a", ignore=True, hash_=_sha("a")),
                _entry("3x3", "Why2", ""),
                _entry("3x3", "Why3", "b", ignore=True, hash_=_sha("b")),
                _entry("3x3", "Why4", ""),
            ]
        }
        three, _ = build_notes([game], lambda g: tags)
        self.assertEqual(three, [])

    def test_moment_emitted_with_ignored_set_recorded(self):
        """Partial ignore: moment still emitted; ignored cats captured in parallel list."""
        from app.services.chess_log_shallow_service import build_notes
        game = _FakeGame(1)
        tags = {
            "0.0": [
                _entry("3x3", "Why1", "clear intent"),
                _entry("3x3", "Why2", "stale", ignore=True, hash_=_sha("stale")),
                _entry("3x3", "Why3", ""),
                _entry("3x3", "Why4", "real lesson"),
            ]
        }
        three, ignored_sets = build_notes([game], lambda g: tags)
        self.assertEqual(len(three), 1)
        n = three[0]
        self.assertIs(n[1], game)  # game object identity
        self.assertEqual((n[2], n[3]), ("0.0", "3x3"))
        self.assertEqual((n[4], n[5], n[6], n[7]), ("clear intent", "stale", "", "real lesson"))
        self.assertEqual(ignored_sets, [frozenset({"Why2"})])

    def test_mismatched_hash_clears_ignore(self):
        """3x3 ignore with mismatched hash is not honoured — cat not in ignored_sets[0]."""
        from app.services.chess_log_shallow_service import build_notes
        game = _FakeGame(1)
        tags = {
            "0.0": [
                _entry("3x3", "Why1", "edited since", ignore=True, hash_=_sha("original")),
                _entry("3x3", "Why2", ""),
                _entry("3x3", "Why3", ""),
                _entry("3x3", "Why4", ""),
            ]
        }
        three, ignored_sets = build_notes([game], lambda g: tags)
        self.assertEqual(len(three), 1)
        self.assertEqual(ignored_sets, [frozenset()])


class TestBuildNotesScope(unittest.TestCase):

    def test_empty_entries_list_is_skipped(self):
        """A path with an empty entries list produces no output."""
        from app.services.chess_log_shallow_service import build_notes
        game = _FakeGame(1)
        tags = {"0.0": []}
        three, ignored_sets = build_notes([game], lambda g: tags)
        self.assertEqual((three, ignored_sets), ([], []))

    def test_tags_resolver_called_per_game(self):
        """The resolver is called once per input game; game object identity threads through."""
        from app.services.chess_log_shallow_service import build_notes
        games = [_FakeGame(10), _FakeGame(11)]
        calls: list = []

        def resolver(g):
            calls.append(g.game_number)
            return {"0.0": [_entry("3x3", "Why1", f"note-{g.game_number}")]}

        three, _ = build_notes(games, resolver)
        self.assertEqual(calls, [10, 11])
        # n[1] is the game object (identity-keyed); confirm the right objects appear in order
        self.assertEqual([n[1].game_number for n in three], [10, 11])
        self.assertIs(three[0][1], games[0])
        self.assertIs(three[1][1], games[1])

    def test_indices_are_sequential_across_games_and_moments(self):
        from app.services.chess_log_shallow_service import build_notes
        tags = {
            "0": [_entry("3x3", "Why1", "a")],
            "0.0": [_entry("3x3", "Why2", "b")],
        }
        three, _ = build_notes([_FakeGame(1), _FakeGame(2)], lambda g: tags)
        self.assertEqual([n[0] for n in three], [0, 1, 2, 3])


if __name__ == "__main__":
    unittest.main()

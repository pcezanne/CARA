"""Count helpers for the Chess Log tab.

Walks CARAChessLog payloads across a list of GameData objects and counts every
logged moment in them: the counts in the report header.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Tuple

from app.models.database_model import GameData
from app.services.chess_log_storage_service import ChessLogStorageService

# Label for the flagged count in report headers (3x3 flags Shallow answers and Vague lessons).
SHALLOW_FLAG_LABEL: str = "Shallow/Vague"


def compute_narrative_counts(
    games: List[GameData],
    get_tags_fn: Callable[[GameData], Dict[str, Any]],
) -> Tuple[int, int, int, int]:
    """Return (n_games, g_with_moments, m_moments, s_flagged) for the narrative scope.

    - n_games:        games in scope
    - g_with_moments: games with at least one logged moment
    - m_moments:      total logged moments (paths) in those games
    - s_flagged:      moments with any Shallow or Vague flag (Ignored flags count)

    Every logged moment counts, whichever side moved.  Never-checked moments (no
    is_shallow/is_vague) are not counted in s_flagged.
    """
    n = g = m = s = 0

    for game in games:
        n += 1

        if not getattr(game, "has_chess_log_tags", False):
            continue

        tags = get_tags_fn(game)
        game_has_moment = False

        for entries in tags.values():
            if not entries:
                continue
            m += 1
            game_has_moment = True
            if _moment_has_flag(entries):
                s += 1

        if game_has_moment:
            g += 1

    return n, g, m, s


def _moment_has_flag(entries: List[Dict[str, Any]]) -> bool:
    """Return True if any entry in this moment has a Shallow or Vague flag.

    Delegates to ChessLogStorageService.entry_has_flag — the same predicate used
    by get_shallow_vague_keys (Show Shallow/Vague Logs), so both code paths agree.
    """
    return any(ChessLogStorageService.entry_has_flag(e) for e in entries)

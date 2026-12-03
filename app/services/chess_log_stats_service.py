"""Player and count helpers for the Chess Log tab.

Walks CARAChessLog payloads across a list of GameData objects and scopes them to a
player and color: the Player dropdown list and the counts in the report header.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Set, Tuple

from app.models.database_model import GameData
from app.services.chess_log_storage_service import ChessLogStorageService
from app.utils.chess_log_color_scoping import own_moves_paths
from app.utils.player_matcher import game_matches_player_color

# Label for the flagged count in report headers (3x3 flags Shallow answers and Vague lessons).
SHALLOW_FLAG_LABEL: str = "Shallow/Vague"


def get_all_players(
    games: List[GameData],
    *,
    get_tags_for_game: Callable[[Any], Dict[str, Any]],
) -> List[Tuple[str, int]]:
    """Return (name, logged_game_count) for players with >= 2 games with logged moments.

    Only games where the player's OWN COLOR has at least one logged moment are
    credited — this avoids crediting both players equally for a game where only
    one side logged moments.

    Args:
        games:            Games to scan.
        get_tags_for_game: Called to read moments for each game.  Pass a
                          main-thread snapshot so the background worker never
                          reads the controller cache directly across threads.
                          Use ``ChessLogStorageService.load_resolved_paths`` for
                          disk-based reads (tests, CLI tools).

    Cost: one callable call per game. Runs in a background worker; acceptable
    for typical datasets.
    """
    counts: Dict[str, int] = {}

    for game in games:
        paths_data = get_tags_for_game(game)
        if not paths_data:
            continue

        # Credit each player once per game, from their own moves only.
        credited: Set[str] = set()
        for name in (game.white, game.black):
            if not (name and name.strip()):
                continue
            n = name.strip()
            if n in credited:
                continue
            own = own_moves_paths(game, paths_data, n.casefold())
            if any(entries for entries in own.values()):
                credited.add(n)
                counts[n] = counts.get(n, 0) + 1

    qualified = [(name, count) for name, count in counts.items() if count >= 2]
    qualified.sort(key=lambda x: (-x[1], x[0]))
    return qualified


def compute_narrative_counts(
    games: List[GameData],
    player: str,
    color_filter: str,
    get_tags_fn: Callable[[GameData], Dict[str, Any]],
) -> Tuple[int, int, int, int]:
    """Return (n_games, g_with_moments, m_moments, s_flagged) for the narrative scope.

    - n_games:        games in scope (match player + color_filter)
    - g_with_moments: games where the player has at least one logged moment
    - m_moments:      total logged moments (paths) for the player in those games
    - s_flagged:      moments with any Shallow or Vague flag (Ignored flags count)

    Only moments on the player's own moves are counted (``own_moves_paths``);
    opponent-logged moves are excluded.  Never-checked moments (no
    is_shallow/is_vague) are not counted in s_flagged.
    """
    player_cf = (player or "").casefold().strip()
    n = g = m = s = 0

    for game in games:
        if not game_matches_player_color(game, player_cf, color_filter):
            continue
        n += 1

        if not getattr(game, "has_chess_log_tags", False):
            continue

        tags = own_moves_paths(game, get_tags_fn(game), player_cf)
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

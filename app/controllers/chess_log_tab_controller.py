"""Controller for the Chess Log tab.

Owns Data Source + Player selection state, three worker threads:
  - ChessLogPlayerDropdownWorker — populates player dropdown from selected games
  - ChessLogNarrativeThread     — runs chess_log_narrative_service.generate_narrative()
  - ChessLogShallowThread       — runs Check Logs

Mirrors the selection/callback injection pattern from PlayerStatsController
(set_get_selected_games_callback, notify_selection_changed) for consistent
wiring in AppController / MainWindow.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple

from PyQt6.QtCore import QMutex, QMutexLocker, QObject, QThread, QTimer, pyqtSignal

from app.models.database_model import GameData
from app.services.ai_service import TokenUsage
from app.services.chess_log_narrative_service import NarrativeResult, generate_narrative
from app.services.chess_log_stats_service import (
    compute_narrative_counts,
    get_all_players,
)
from app.services.chess_log_storage_service import ChessLogStorageService
from app.services.user_settings_service import UserSettingsService
from app.utils.chess_log_color_scoping import own_moves_paths
from app.utils.player_matcher import game_matches_player_color
from app.utils.ai_provider_config import (
    get_available_models as _get_available_models,
    resolve_default_provider,
)

_PROVIDER_DISPLAY: Dict[str, str] = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "custom": "Custom",
}


class ChessLogPlayerDropdownWorker(QThread):
    """Populate the player dropdown from the current game set."""

    players_ready = pyqtSignal(list)   # List[Tuple[str, int]]

    def __init__(
        self,
        games: List[GameData],
        snapshot: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> None:
        super().__init__()
        self._games = games
        self._snapshot = snapshot  # {id(game): paths_data} captured on the main thread
        self._cancelled = False
        self._mutex = QMutex()

    def cancel(self) -> None:
        with QMutexLocker(self._mutex):
            self._cancelled = True

    def run(self) -> None:
        with QMutexLocker(self._mutex):
            if self._cancelled:
                return
        snap = self._snapshot
        players = get_all_players(self._games, get_tags_for_game=lambda g: snap.get(id(g), {}))
        with QMutexLocker(self._mutex):
            if not self._cancelled:
                self.players_ready.emit(players)


class ChessLogShallowThread(QThread):
    """Classify 3x3 why-notes (INTENT/LESSON) off the UI thread.

    Emits a single shallow_ready with the results when the API call completes.  A run
    that is cancelled, or ends in an unexpected error, after the call already returned
    answers emits ``shallow_salvaged`` with what was classified (never together with
    shallow_ready), so those answers can still be recorded.
    """

    shallow_ready = pyqtSignal(object, object, object, object, str)  # (shallow_keys, vague_keys, classified_keys, Optional[TokenUsage], model_label)
    shallow_salvaged = pyqtSignal(object, object, object, object, str)  # same payload as shallow_ready; record only
    shallow_failed = pyqtSignal(str)             # hard error — no results follow
    shallow_partial = pyqtSignal(str)            # informational: N notes unparsed, results follow

    def __init__(
        self,
        games: List[GameData],
        provider: str,
        model: str,
        api_key: str,
        base_url_override: Optional[str],
        config: Optional[Dict[str, Any]],
        timeout_seconds: int,
        three_notes: List[Tuple[int, Any, str, str, str, str, str, str]],  # (idx, game, pk, preset, w1..w4)
        three_ignored_sets: Optional[List[FrozenSet[str]]] = None,    # parallel to three_notes: cats ignored per note
    ) -> None:
        super().__init__()
        self._games = games
        self._provider = provider
        self._model = model
        self._api_key = api_key
        self._base_url_override = base_url_override
        self._config = config
        self._timeout_seconds = timeout_seconds
        self._three_notes = three_notes
        self._three_ignored_sets = three_ignored_sets
        self._cancelled = False
        self._mutex = QMutex()

    def cancel(self) -> None:
        with QMutexLocker(self._mutex):
            self._cancelled = True

    def _merge_results(self, three_result) -> Dict[str, Any]:
        """Turn the (possibly missing) call result into one outcome.

        A call that returned no result although it had notes (never made, because the
        run was cancelled first) counts as all-unparsed, like a failed call.
        """
        shallow: frozenset = frozenset()
        vague: frozenset = frozenset()
        unparsed: tuple = tuple(range(len(self._three_notes)))
        usage: Optional[Any] = None
        model_id = self._model

        if three_result is not None and three_result.success:
            # B11: only trust unparsed_indices on success; failure → all unparsed
            unparsed = three_result.unparsed_indices
            shallow = frozenset(three_result.shallow_keys)
            vague = frozenset(three_result.vague_keys)
            model_id = three_result.model
            usage = three_result.usage

        # Build lookup {(gn, pk): ignored_cats} for filtering verdicts of ignored answers.
        three_ignored_lookup: Dict[Tuple[int, str], FrozenSet[str]] = {}
        if self._three_ignored_sets:
            for i, n in enumerate(self._three_notes):
                if i < len(self._three_ignored_sets):
                    three_ignored_lookup[(n[1], n[2])] = self._three_ignored_sets[i]

        # Filter out verdicts for ignored answers.
        shallow = frozenset(
            k for k in shallow if k[3] not in three_ignored_lookup.get((k[0], k[1]), frozenset())
        )
        vague = frozenset(
            k for k in vague if k[3] not in three_ignored_lookup.get((k[0], k[1]), frozenset())
        )

        # Build classified_keys — notes that received a parsed verdict this run.
        # Keys are 4-tuples (game, path_key, preset, cat) where game is the GameData
        # object (identity-keyed): four keys per parsed note, one per Why answer.
        # Ignored cats are excluded: an ignored answer never appears in classified_keys.
        unparsed_set = frozenset(unparsed)
        classified_keys = frozenset(
            (n[1], n[2], "3x3", cat)
            for i, n in enumerate(self._three_notes)
            if i not in unparsed_set
            for cat in ("Why1", "Why2", "Why3", "Why4")
            if cat not in three_ignored_lookup.get((n[1], n[2]), frozenset())
        )

        provider_display = _PROVIDER_DISPLAY.get(self._provider.lower(), self._provider)
        return {
            "shallow": shallow,
            "vague": vague,
            "classified": classified_keys,
            "usage": usage,
            "model_label": f"{provider_display} {model_id}",
            "unparsed": len(unparsed),
        }

    def _salvage(self, three_result) -> None:
        """Hand back what a cut-short run already classified, so it can still be recorded."""
        try:
            outcome = self._merge_results(three_result)
            if outcome["classified"]:
                self.shallow_salvaged.emit(
                    outcome["shallow"], outcome["vague"], outcome["classified"],
                    outcome["usage"], outcome["model_label"],
                )
        except Exception:
            pass

    def run(self) -> None:
        three_result = None
        try:
            with QMutexLocker(self._mutex):
                if self._cancelled:
                    return
            from app.services.chess_log_shallow_service import classify_notes_3x3

            if self._three_notes:
                three_result = classify_notes_3x3(
                    notes=self._three_notes,
                    provider=self._provider,
                    model=self._model,
                    api_key=self._api_key,
                    base_url_override=self._base_url_override,
                    config=self._config,
                    timeout_seconds=self._timeout_seconds,
                )
                with QMutexLocker(self._mutex):
                    if self._cancelled:
                        self._salvage(three_result)
                        return

            # The call failed → hard failure.
            if three_result is not None and not three_result.success:
                self.shallow_failed.emit(three_result.error or "3x3 classification failed.")
                return

            outcome = self._merge_results(three_result)
            merged_shallow, merged_vague = outcome["shallow"], outcome["vague"]

            msgs = (self._config or {}).get("ui", {}).get("dialogs", {}).get(
                "chess_log_messages", {}
            ).get("shallow_notes", {})
            s = lambda n: "" if n == 1 else "s"

            total_unparsed = outcome["unparsed"]
            total_flagged = len(merged_shallow) + len(merged_vague)
            total_input = len(self._three_notes)

            # An error only when no note at all could be read; a run that read some notes
            # and flagged none is a partial run (notice + shallow_ready), so its checks are recorded.
            if total_unparsed > 0 and total_unparsed >= total_input:
                tmpl = msgs.get("all_failed", {}).get(
                    "message_template",
                    "None of the {count} note{s_suffix} could be classified. "
                    "Try again; the model's reply couldn't be read.",
                )
                msg = tmpl.format(count=total_input, s_suffix=s(total_input))
                self.shallow_failed.emit(msg)
                return
            if total_unparsed > 0:
                tmpl = msgs.get("partial", {}).get(
                    "message_template",
                    "{unparsed} of {total} note{s_suffix} couldn't be classified "
                    "— left unchanged. Flagged {flagged}.",
                )
                msg = tmpl.format(
                    unparsed=total_unparsed,
                    total=total_input,
                    s_suffix=s(total_input),  # the noun follows {total}: "1 of 5 notes"
                    flagged=total_flagged,
                )
                self.shallow_partial.emit(msg)

            self.shallow_ready.emit(
                merged_shallow,
                merged_vague,
                outcome["classified"],
                outcome["usage"],
                outcome["model_label"],
            )
        except Exception as exc:
            self._salvage(three_result)
            self.shallow_failed.emit(f"Unexpected error: {exc}")


class ChessLogNarrativeThread(QThread):
    """Run chess_log_narrative_service.generate_narrative() off the UI thread."""

    narrative_ready = pyqtSignal(str, list, object)   # narrative_text, shallow_flags, Optional[TokenUsage]
    narrative_failed = pyqtSignal(str)                # error message

    def __init__(
        self,
        games: List[GameData],
        provider: str,
        model: str,
        api_key: str,
        base_url_override: Optional[str],
        player: str,
        color_filter: str,
        config: Optional[Dict[str, Any]],
        timeout_seconds: int = 60,
        token_limit: Optional[int] = None,
        snapshot: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> None:
        super().__init__()
        self._games = games
        self._provider = provider
        self._model = model
        self._api_key = api_key
        self._base_url_override = base_url_override
        self._player = player
        self._color_filter = color_filter
        self._config = config
        self._timeout_seconds = timeout_seconds
        self._token_limit = token_limit
        self._snapshot = snapshot  # {id(game): paths_data} captured on the main thread
        self._cancelled = False
        self._mutex = QMutex()

    def cancel(self) -> None:
        with QMutexLocker(self._mutex):
            self._cancelled = True

    def run(self) -> None:
        try:
            with QMutexLocker(self._mutex):
                if self._cancelled:
                    return
            snap = self._snapshot
            narrative_result = generate_narrative(
                games=self._games,
                provider=self._provider,
                model=self._model,
                api_key=self._api_key,
                base_url_override=self._base_url_override,
                player=self._player,
                color_filter=self._color_filter,
                config=self._config,
                timeout_seconds=self._timeout_seconds,
                token_limit=self._token_limit,
                get_tags_for_game=lambda g: snap.get(id(g), {}),
            )
            with QMutexLocker(self._mutex):
                if self._cancelled:
                    return
            if narrative_result.success:
                self.narrative_ready.emit(
                    narrative_result.text, narrative_result.shallow_flags, narrative_result.usage
                )
            else:
                self.narrative_failed.emit(narrative_result.text)
        except Exception as exc:
            self.narrative_failed.emit(f"Unexpected error: {exc}")


# Default max output tokens for the Narrative Summary (the Tokens spin box in the Chess Log tab).
DEFAULT_NARRATIVE_TOKEN_LIMIT = 12000
CHESS_LOG_AI_TIMEOUT_KEY = "ai_timeout_seconds"  # under user_settings.chess_log


SOURCE_LABELS = [
    "None",
    "Active Database",
    "All Open Databases",
    "Selected games (Active Database)",
    "Selected games (All Open Databases)",
]


@dataclass(frozen=True)
class CheckLogMoment:
    """One (game, path_key, preset) moment carrying a saved Check Logs flag."""

    game: GameData
    path_key: str
    preset: str
    entries: List[Dict[str, Any]]
    shallow_cats: FrozenSet[str] = frozenset()
    vague_cats: FrozenSet[str] = frozenset()


class ChessLogTabController(QObject):
    """Controller for the Chess Log detail tab."""

    players_ready = pyqtSignal(list)       # List[Tuple[str, int]]
    player_selection_cleared = pyqtSignal()  # view should reset player combo to unselected
    narrative_ready = pyqtSignal(str, list, object)  # narrative_text, shallow_flags, Optional[TokenUsage]
    narrative_failed = pyqtSignal(str)
    shallow_ready = pyqtSignal(object, object, object, object)  # (shallow_keys, vague_keys, classified_keys, Optional[TokenUsage])
    shallow_failed = pyqtSignal(str)             # hard error — no results follow
    shallow_partial = pyqtSignal(str)            # informational: N notes unparsed, results follow
    # Recording a run's results into the games failed: (message, results_follow).  True means
    # shallow_ready follows and the results dialog shows the message; False means there is no dialog.
    check_record_failed = pyqtSignal(str, bool)
    ai_configured_changed = pyqtSignal(bool)  # True when LLM becomes available or unavailable
    ai_model_changed = pyqtSignal()           # default provider or model changed in AI Settings
    results_invalidated = pyqtSignal()        # stored results were cleared (game set, source, player or colour changed); view resets its display

    def __init__(
        self,
        config: Dict[str, Any],
        database_controller: Any,
    ) -> None:
        super().__init__()
        self._config = config
        self._database_controller = database_controller
        # Last AI provider state announced via ai_configured_changed / ai_model_changed.
        self._ai_baseline: tuple = (False, None)

        self._source_selection: int = 0   # 0=None, 1=Active, 2=All, 3=SelectedActive, 4=SelectedAll
        self._current_player: str = ""
        self._color_filter: str = "both"
        self._player_explicit_selected: bool = False
        self._get_selected_games_callback: Optional[Callable[[bool], List[GameData]]] = None

        self._dropdown_worker: Optional[ChessLogPlayerDropdownWorker] = None
        # Last Player-dropdown list the worker produced; a rebuilt view repopulates from it.
        self._last_players: List[Tuple[str, int]] = []
        self._narrative_thread: Optional[ChessLogNarrativeThread] = None
        self._shallow_thread: Optional[ChessLogShallowThread] = None

        # Narrative-panel ephemeral settings (not persisted except timeout).
        self._narrative_token_limit: int = DEFAULT_NARRATIVE_TOKEN_LIMIT
        self._narrative_model_override: Optional[str] = None
        self._chess_log_controller: Optional[Any] = None
        self._pending_narrative_model_label: str = ""

        # Result cache — survives view rebuilds (e.g. theme change) so the narrative
        # and shallow-check results are re-displayed on the fresh view without
        # requiring the user to regenerate them.  Cleared on data-context changes
        # (database switch, source change) but NOT on cosmetic changes.
        self._cached_narrative: str = ""
        self._cached_narrative_flags: list = []
        self._cached_narrative_usage: Optional[Any] = None
        self._cached_narrative_counts: Optional[Tuple[int, int, int, int]] = None
        self._cached_narrative_generated_at: str = ""
        self._cached_narrative_model_label: str = ""
        self._cached_shallow_keys: FrozenSet = frozenset()
        self._cached_vague_keys: FrozenSet = frozenset()
        self._cached_shallow_usage: Optional[Any] = None
        self._cached_shallow_model_label: str = ""
        self._cached_shallow_timestamp: str = ""  # UTC ISO-8601; set when shallow_ready fires

        self._selection_debounce = QTimer(self)
        self._selection_debounce.setSingleShot(True)
        self._selection_debounce.timeout.connect(self._on_selection_debounced)
        self._selection_debounce_ms = 100
        # Coalesces the burst of chess_log_changed / game-set signals (one per
        # game on a multi-game save) into a single dropdown + game-set refresh.
        self._data_changed_debounce = QTimer(self)
        self._data_changed_debounce.setSingleShot(True)
        self._data_changed_debounce.timeout.connect(self._on_data_changed_debounced)
        self._data_changed_debounce_ms = 100
        self._watched_database_models: List[Any] = []

        # Generation counter: incremented by _clear_result_cache() on every game-set
        # change.  Captured into _narrative_launch_gen / _shallow_launch_gen when a
        # thread starts; results whose captured gen no longer matches the current gen
        # are silently discarded so an in-flight run on game-set A cannot appear on B.
        self._game_set_generation: int = 0
        self._narrative_launch_gen: int = 0
        # Games and tag snapshot captured by request_narrative(); the header counts
        # are computed from these so they describe the same data as the text.
        self._narrative_request_games: Optional[List[GameData]] = None
        self._narrative_request_snapshot: Optional[Dict[int, Dict[str, Any]]] = None
        self._shallow_launch_gen: int = 0
        # Last resolved game-set identity key; compared in _check_game_set_changed to
        # detect mid-session changes (e.g. selected-game source 3/4 picks different rows).
        self._last_game_set_key: Optional[frozenset] = None

        self._connect_to_database_panel_model()

    # ------------------------------------------------------------------
    # Public API — called by AppController / MainWindow
    # ------------------------------------------------------------------

    def set_get_selected_games_callback(
        self, callback: Optional[Callable[[bool], List[GameData]]]
    ) -> None:
        self._get_selected_games_callback = callback

    def set_chess_log_controller(self, controller: Any) -> None:
        """Inject ChessLogController for Chess Log dialogs.

        Subscribes to its chess_log_changed signal: any Chess Log change (pending
        edits included) schedules one debounced dropdown + game-set refresh.
        """
        old = self._chess_log_controller
        if old is not None:
            try:
                old.chess_log_changed.disconnect(self._on_chess_log_changed)
            except (TypeError, RuntimeError):
                pass
        self._chess_log_controller = controller
        if controller is not None:
            controller.chess_log_changed.connect(self._on_chess_log_changed)

    def get_chess_log_controller(self) -> Optional[Any]:
        """Return the injected ChessLogController."""
        return self._chess_log_controller

    def resolve_games(self) -> List[GameData]:
        """Public wrapper around _resolve_games()."""
        return self._resolve_games()

    def has_player_selected(self) -> bool:
        """True iff the user has explicitly picked a player in the Player dropdown."""
        return self._player_explicit_selected

    def get_tags_for_game(self, game: GameData) -> Dict[str, Any]:
        """Return Chess Log moments for *game* (delegates to ChessLogController).

        The injected ChessLogController (set_chess_log_controller) is required;
        raises RuntimeError when it is missing rather than reading storage around
        the owner.
        """
        if self._chess_log_controller is None:
            raise RuntimeError(
                "ChessLogTabController has no ChessLogController; "
                "call set_chess_log_controller() first"
            )
        return self._chess_log_controller.get_tags_for_game(game)

    @staticmethod
    def _live_settings() -> Dict[str, Any]:
        """Current user settings, read at the moment of use (never cached)."""
        return UserSettingsService.get_instance().get_settings()

    def on_ai_settings_changed(self) -> None:
        """Re-resolve the AI provider from live settings; emit change signals if it moved."""
        provider_tuple = resolve_default_provider(self._live_settings())
        is_configured = provider_tuple is not None
        key = (provider_tuple[0], provider_tuple[1]) if provider_tuple else None
        was_configured, old_key = self._ai_baseline
        self._ai_baseline = (is_configured, key)
        if was_configured != is_configured:
            self.ai_configured_changed.emit(is_configured)
        if old_key != key:
            self._narrative_model_override = None
            self.ai_model_changed.emit()

    def set_user_settings(self, user_settings: Dict[str, Any]) -> None:
        """Re-check the AI provider after settings load.

        AI settings themselves are never cached here; they are read live from
        UserSettingsService.
        """
        self.on_ai_settings_changed()

    def is_ai_configured(self) -> bool:
        return resolve_default_provider(self._live_settings()) is not None

    def get_last_narrative_result(self) -> tuple:
        """Return (narrative, flags, usage) from the most recent successful generation."""
        return self._cached_narrative, self._cached_narrative_flags, self._cached_narrative_usage

    def get_last_narrative_metadata(self) -> tuple:
        """Return (generated_at, model_label, n_games, g_games, m_moments, s_flagged)."""
        n, g, m, s = self._cached_narrative_counts or (0, 0, 0, 0)
        return (
            self._cached_narrative_generated_at,
            self._cached_narrative_model_label,
            n, g, m, s,
        )

    def get_last_shallow_result(self) -> tuple:
        """Return (shallow_keys, vague_keys, usage) from the most recent Check Logs run.

        The keys are frozensets (empty, never None) and are the *session* verdicts,
        saved or not; exports use saved flags (get_check_log_moments) instead.
        """
        return self._cached_shallow_keys, self._cached_vague_keys, self._cached_shallow_usage

    def get_source_selection(self) -> int:
        """Return the Data Source index (0=None … 4=SelectedAll)."""
        return self._source_selection

    def get_last_players(self) -> List[Tuple[str, int]]:
        """Return the latest Player-dropdown list as (name, logged count) pairs."""
        return list(self._last_players)

    def get_player_display_name(self) -> str:
        """Return the selected player's name as listed in the Player dropdown, or ''."""
        return self._current_player

    def get_source_label(self) -> str:
        """Return the Data Source label (e.g. 'Active Database') for the current selection."""
        if 0 <= self._source_selection < len(SOURCE_LABELS):
            return SOURCE_LABELS[self._source_selection]
        return ""

    def get_source_description(self) -> str:
        """Return the Data Source label, followed by ': <database names>' when known."""
        label = self.get_source_label()
        files = self.get_current_source_filenames()
        return f"{label}: {', '.join(files)}" if files else label

    def get_check_log_moments(self) -> List["CheckLogMoment"]:
        """Return the saved Check Logs flags for the games in scope and selected player.

        Exports (text, HTML, PDF) all list these.  Only saved is_shallow/is_vague
        flags count, never a classifier verdict that was cancelled or edited since,
        so the result agrees with Show Shallow/Vague Logs and the narrative header's
        flagged count.  Scope mirrors compute_narrative_counts: games matching the
        player and colour filter, and only the player's own moves (``own_moves_paths``).
        """
        chess_log_ctrl = self._chess_log_controller
        if chess_log_ctrl is None or not self._current_player:
            return []
        player_cf = self._current_player.casefold().strip()
        games = [
            g for g in self._resolve_games()
            if game_matches_player_color(g, player_cf, self._color_filter)
            and getattr(g, "has_chess_log_tags", False)
        ]
        shallow_keys, vague_keys = chess_log_ctrl.get_shallow_vague_keys(games)
        moments: List[CheckLogMoment] = []
        for game in games:
            own = own_moves_paths(game, chess_log_ctrl.get_tags_for_game(game), player_cf)
            for path_key, entries in own.items():
                if not entries:
                    continue
                by_preset: Dict[str, List[Dict[str, Any]]] = {}
                for e in entries:
                    if e.get("preset", ""):
                        by_preset.setdefault(e["preset"], []).append(e)
                for preset, preset_entries in by_preset.items():
                    if not any(ChessLogStorageService.entry_has_flag(e) for e in preset_entries):
                        continue
                    shallow_cats = frozenset(
                        c for c in ("Why1", "Why2", "Why3") if (game, path_key, preset, c) in shallow_keys
                    )
                    vague_cats = frozenset(
                        c for c in ("Why4",) if (game, path_key, preset, c) in vague_keys
                    )
                    moments.append(CheckLogMoment(
                        game=game, path_key=path_key, preset=preset, entries=preset_entries,
                        shallow_cats=shallow_cats, vague_cats=vague_cats,
                    ))
        return moments

    def get_cached_shallow_model_label(self) -> str:
        """Return '<Provider> <model-id>' from the most recent Check Logs run, or '' if none."""
        return self._cached_shallow_model_label

    def get_cached_shallow_timestamp(self) -> str:
        """Return UTC ISO-8601 timestamp when the last Check Logs result arrived, or ''."""
        return self._cached_shallow_timestamp

    def _clear_result_cache(self) -> None:
        """Drop every stored result and tell the view; the only place results are cleared."""
        self._game_set_generation += 1
        self._last_game_set_key = None
        self._cached_narrative = ""
        self._cached_narrative_flags = []
        self._cached_narrative_usage = None
        self._cached_narrative_counts = None
        self._cached_narrative_generated_at = ""
        self._cached_narrative_model_label = ""
        self._cached_shallow_keys = frozenset()
        self._cached_vague_keys = frozenset()
        self._cached_shallow_usage = None
        self._cached_shallow_model_label = ""
        self._cached_shallow_timestamp = ""
        self.results_invalidated.emit()

    # --- narrative panel controls ---

    def get_narrative_timeout_seconds(self) -> int:
        """Return Chess Log's own AI timeout (``chess_log.ai_timeout_seconds``), read live.

        Falls back to the config default when the key is absent. Independent of
        AI Summary's timeout.
        """
        stored = self._live_settings().get("chess_log", {}).get(CHESS_LOG_AI_TIMEOUT_KEY)
        if stored is None:
            return self._default_ai_timeout_seconds()
        return int(stored)

    def set_narrative_timeout_seconds(self, seconds: int) -> None:
        """Persist the timeout to ``chess_log.ai_timeout_seconds``."""
        try:
            UserSettingsService.get_instance().update_chess_log_settings(
                {CHESS_LOG_AI_TIMEOUT_KEY: int(seconds)}
            )
        except Exception:
            pass

    def _default_ai_timeout_seconds(self) -> int:
        """Default Chess Log AI timeout from config.json."""
        cfg = self._config
        if not cfg.get("ui", {}).get("panels", {}).get("detail", {}).get("chess_log_tab", {}).get("ai", {}):
            from app.config.config_loader import ConfigLoader
            cfg = ConfigLoader().load()
        return int(cfg["ui"]["panels"]["detail"]["chess_log_tab"]["ai"]["default_timeout_seconds"])

    def get_narrative_token_limit(self) -> int:
        return self._narrative_token_limit

    def set_narrative_token_limit(self, limit: int) -> None:
        self._narrative_token_limit = limit

    def set_narrative_model_override(self, model: Optional[str]) -> None:
        """Set a specific model to use for narrative generation (None = provider default)."""
        self._narrative_model_override = model or None

    def get_narrative_model_override(self) -> Optional[str]:
        """Return the user's currently persisted model override, or None."""
        return self._narrative_model_override

    def get_available_models(self) -> List[str]:
        """Return model IDs available for the active provider."""
        return _get_available_models(self._live_settings())

    def get_default_narrative_model(self) -> Optional[str]:
        """Return the default model ID for the active provider, or None if unconfigured."""
        provider_tuple = resolve_default_provider(self._live_settings())
        return provider_tuple[1] if provider_tuple else None

    def set_source_selection(self, source: int) -> None:
        """Set the Data Source (0=None, 1=Active, 2=All, 3=SelectedActive, 4=SelectedAll)."""
        self._source_selection = source
        self._player_explicit_selected = False
        self._last_players = []
        self._clear_result_cache()
        if source == 0:
            return
        self._start_dropdown_worker(self._resolve_games())

    def set_player_selection(self, player: str) -> None:
        self._current_player = player or ""
        self._player_explicit_selected = True
        self._clear_result_cache()
        self._kick_debounce()

    def set_color_filter(self, color_filter: str) -> None:
        self._color_filter = color_filter
        self._clear_result_cache()
        self._kick_debounce()

    def notify_selection_changed(self) -> None:
        """Called when database table selection changes (sources 3/4 only)."""
        if self._source_selection not in (3, 4):
            return
        self._kick_debounce()

    def request_narrative(self) -> None:
        """Start the narrative generation worker (idempotent: cancels running thread)."""
        if self._source_selection == 0:
            self.narrative_failed.emit("Please select a Data Source first.")
            return
        if not self._current_player:
            self.narrative_failed.emit("Please select a player first.")
            return
        provider_tuple = resolve_default_provider(self._live_settings())
        if not provider_tuple:
            self.narrative_failed.emit("No AI provider configured.")
            return
        provider, default_model, api_key, base_url = provider_tuple
        model = self._narrative_model_override or default_model
        provider_display = _PROVIDER_DISPLAY.get(provider.lower(), provider)
        self._pending_narrative_model_label = f"{provider_display} {model}"
        games = self._resolve_games()
        if not games:
            self.narrative_failed.emit("No games in scope.")
            return
        self._cancel_narrative_thread()
        snapshot = self._snapshot_tags(games)
        self._narrative_request_games = games
        self._narrative_request_snapshot = snapshot
        thread = ChessLogNarrativeThread(
            games=games,
            provider=provider,
            model=model,
            api_key=api_key,
            base_url_override=base_url,
            player=self._current_player,
            color_filter=self._color_filter,
            config=self._config,
            timeout_seconds=self.get_narrative_timeout_seconds(),
            token_limit=self._narrative_token_limit,
            snapshot=snapshot,
        )
        thread.narrative_ready.connect(self._on_narrative_thread_ready)
        thread.narrative_failed.connect(self._on_narrative_thread_failed)
        thread.finished.connect(self._on_narrative_finished)
        self._narrative_thread = thread
        self._narrative_launch_gen = self._game_set_generation
        thread.start()

    def request_flag_shallow_notes(self) -> None:
        """Start shallow-note classification off the UI thread.

        Gathers all non-empty why-notes from games in scope, then spawns
        ChessLogShallowThread. On completion, emits ``shallow_ready`` with the
        set of (game, path_key, preset) keys whose notes were judged
        SHALLOW, and writes is_shallow onto each affected entry in the cache.
        Emits ``shallow_failed`` on error.
        """
        provider_tuple = resolve_default_provider(self._live_settings())
        if not provider_tuple:
            self.shallow_failed.emit("No AI provider configured.")
            return
        provider, default_model, api_key, base_url = provider_tuple
        model = self._narrative_model_override or default_model

        games = self._resolve_games()
        from app.services.chess_log_shallow_service import build_notes
        three_notes, three_ignored_sets = build_notes(games, self.get_tags_for_game)

        if not three_notes:
            self._finish_shallow_run(set(), set(), frozenset(), None)
            return

        self._cancel_shallow_thread()
        thread = ChessLogShallowThread(
            games=games,
            provider=provider,
            model=model,
            api_key=api_key,
            base_url_override=base_url,
            config=self._config,
            timeout_seconds=self.get_narrative_timeout_seconds(),
            three_notes=three_notes,
            three_ignored_sets=three_ignored_sets,
        )
        thread.shallow_ready.connect(self._on_shallow_thread_ready)
        thread.shallow_failed.connect(self._on_shallow_thread_failed)
        thread.shallow_partial.connect(self._on_shallow_thread_partial)
        thread.shallow_salvaged.connect(self._on_shallow_thread_salvaged)
        thread.finished.connect(self._on_shallow_thread_finished)
        self._shallow_thread = thread
        self._shallow_launch_gen = self._game_set_generation
        thread.start()

    def _on_narrative_thread_ready(self, narrative: str, flags: list, usage) -> None:
        if self._narrative_launch_gen != self._game_set_generation:
            return
        from datetime import datetime
        self._cached_narrative = narrative
        self._cached_narrative_flags = list(flags)
        self._cached_narrative_usage = usage
        self._cached_narrative_generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
        self._cached_narrative_model_label = self._pending_narrative_model_label
        games = self._narrative_request_games
        snapshot = self._narrative_request_snapshot
        if games is None or snapshot is None:
            games = self._resolve_games()
            snapshot = self._snapshot_tags(games)
        self._cached_narrative_counts = compute_narrative_counts(
            games, self._current_player, self._color_filter,
            lambda g: snapshot.get(id(g), {}),
        )
        self.narrative_ready.emit(narrative, flags, usage)

    def _on_narrative_thread_failed(self, message: str) -> None:
        if self._narrative_launch_gen != self._game_set_generation:
            return
        self._cached_narrative = ""
        self._cached_narrative_flags = []
        self._cached_narrative_usage = None
        self._cached_narrative_counts = None
        self._cached_narrative_generated_at = ""
        self._cached_narrative_model_label = ""
        self.narrative_failed.emit(message)

    def _on_shallow_thread_ready(self, shallow_keys, vague_keys, classified_keys, usage, model_label: str = "") -> None:
        """Record the run's results, cache them and pass them to the view."""
        if self._shallow_launch_gen != self._game_set_generation:
            # The tab moved on (source, player or database changed) while the run was going.
            # There is no dialog to show, but what the run classified is still recorded.
            self._record_orphaned_run(shallow_keys, vague_keys, classified_keys, model_label)
            return
        self._finish_shallow_run(shallow_keys, vague_keys, classified_keys, usage, model_label)

    def _on_shallow_thread_salvaged(self, shallow_keys, vague_keys, classified_keys, usage, model_label: str = "") -> None:
        """A run was cut short (cancelled or an unexpected error) after some answers were classified."""
        self._record_orphaned_run(shallow_keys, vague_keys, classified_keys, model_label)

    def _finish_shallow_run(self, shallow_keys, vague_keys, classified_keys, usage, model_label: str = "") -> None:
        """Record a finished Check Logs run, store its result and announce it; every finished run ends here.

        The run's results are written into the games before the results dialog opens, so
        paid results are never lost.  If that fails, the message is announced first and the
        results dialog still opens, saying so.
        """
        from datetime import datetime, timezone
        self._cached_shallow_keys = frozenset(shallow_keys or ())
        self._cached_vague_keys = frozenset(vague_keys or ())
        self._cached_shallow_usage = usage
        self._cached_shallow_model_label = model_label
        self._cached_shallow_timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        error = self._record_check_run(
            self._cached_shallow_keys, self._cached_vague_keys, frozenset(classified_keys or ()),
            model_label, self._cached_shallow_timestamp,
        )
        if error:
            self.check_record_failed.emit(error, True)
        self.shallow_ready.emit(shallow_keys, vague_keys, classified_keys, usage)

    def _record_orphaned_run(self, shallow_keys, vague_keys, classified_keys, model_label: str) -> None:
        """Record a run that has no results dialog to show; tell the user if that fails."""
        from datetime import datetime, timezone
        error = self._record_check_run(
            frozenset(shallow_keys or ()), frozenset(vague_keys or ()), frozenset(classified_keys or ()),
            model_label, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        if error:
            self.check_record_failed.emit(error, False)

    def _record_check_run(
        self, shallow_keys, vague_keys, classified_keys, model_label: str, timestamp: str
    ) -> Optional[str]:
        """Write a run's results into the games through ``commit_check_record``.

        Records exactly what the results dialog's Save recorded before #104: the verdict flags,
        check hashes, stale-flag clears and ``_check_run``, for the answers in ``classified_keys``
        only.  A run that classified nothing records nothing.  Returns None on success, or a
        message saying what was not recorded.
        """
        chess_log_ctrl = self._chess_log_controller
        if not classified_keys:
            return None
        failure = (
            "The results of this Check Logs run could not be recorded in your games, "
            "so they are not saved."
        )
        if chess_log_ctrl is None:
            return failure
        from app.services.chess_log_check_record_service import build_row_decisions, commit_check_record
        check_run_info = {"model": model_label, "date": timestamp} if model_label and timestamp else None
        try:
            games = list(dict.fromkeys(list(self._resolve_games()) + [key[0] for key in classified_keys]))
            rows = build_row_decisions(chess_log_ctrl, games, shallow_keys, vague_keys)
            result = commit_check_record(
                chess_log_ctrl, games, rows, shallow_keys, vague_keys, classified_keys, check_run_info,
            )
        except Exception as exc:
            from app.services.logging_service import LoggingService
            LoggingService.get_instance().error(f"Check Logs: recording the run failed: {exc}")
            return failure
        if result.failed:
            s = "" if result.failed == 1 else "s"
            return f"{failure} ({result.failed} game{s} could not be written.)"
        return None

    def _on_shallow_thread_partial(self, message: str) -> None:
        if self._shallow_launch_gen != self._game_set_generation:
            return
        self.shallow_partial.emit(message)

    def _on_shallow_thread_failed(self, message: str) -> None:
        if self._shallow_launch_gen != self._game_set_generation:
            return
        self.shallow_failed.emit(message)

    def _cancel_shallow_thread(self) -> None:
        if self._shallow_thread:
            try:
                if self._shallow_thread.isRunning():
                    self._shallow_thread.cancel()
                    self._shallow_thread.finished.disconnect()
                    self._shallow_thread = None
                    return
                self._shallow_thread.finished.disconnect()
            except RuntimeError:
                pass
            self._shallow_thread = None

    def _on_shallow_thread_finished(self) -> None:
        try:
            if self._shallow_thread:
                self._shallow_thread.finished.disconnect()
        except RuntimeError:
            pass
        self._shallow_thread = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _on_chess_log_changed(self, _game=None) -> None:
        self._data_changed_debounce.start(self._data_changed_debounce_ms)

    def _on_data_changed_debounced(self) -> None:
        """Refresh after a Chess Log or game-set change.

        With a player selected the dropdown refreshes and the game set is
        re-checked; otherwise only the dropdown counts need updating.
        """
        if self._source_selection == 0:
            return
        if self._player_explicit_selected:
            self._refresh_players_and_game_set()
        else:
            self._start_dropdown_worker(self._resolve_games())

    def _watch_database_models(self) -> None:
        """Subscribe to game-set changes of every open database (idempotent)."""
        panel_model = self._database_controller.get_panel_model()
        if not panel_model:
            return
        try:
            models = list(panel_model.get_all_database_models())
        except TypeError:
            return
        for db in models:
            if any(db is w for w in self._watched_database_models):
                continue
            db.stats_relevant_data_change.connect(self._on_chess_log_changed)
            self._watched_database_models.append(db)

    def _kick_debounce(self) -> None:
        self._selection_debounce.stop()
        self._selection_debounce.start(self._selection_debounce_ms)

    def _on_selection_debounced(self) -> None:
        if self._source_selection == 0:
            return
        if not self._player_explicit_selected:
            return
        if self._source_selection in (3, 4):
            self._refresh_players_and_game_set()
        else:
            self._check_game_set_changed()

    def _refresh_players_and_game_set(self) -> None:
        games = self._resolve_games()
        snapshot = self._snapshot_tags(games)
        self._start_dropdown_worker(games, snapshot=snapshot)
        self._check_game_set_changed(games=games)

    def _snapshot_tags(self, games: List[GameData]) -> Dict[int, Dict[str, Any]]:
        """Capture a main-thread snapshot of tags for all games.

        Called before starting background workers so they never read the
        controller cache directly across threads.  Returns {id(game): paths_data}.
        """
        return {id(g): self.get_tags_for_game(g) for g in games}

    def _check_game_set_changed(self, games: Optional[List[GameData]] = None) -> None:
        """Drop the stored results when the game set differs from the last one seen (#77).

        The set changes mid-session when, for example, the selected-game sources (3/4)
        pick different rows.
        """
        if self._source_selection == 0:
            return
        if games is None:
            games = self._resolve_games()
        new_key = frozenset(id(g) for g in games)
        if self._last_game_set_key is not None and new_key != self._last_game_set_key:
            self._clear_result_cache()
        self._last_game_set_key = new_key

    def _start_dropdown_worker(
        self,
        games: List[GameData],
        snapshot: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> None:
        self._cancel_dropdown_worker()
        if snapshot is None:
            snapshot = self._snapshot_tags(games)
        worker = ChessLogPlayerDropdownWorker(games=games, snapshot=snapshot)
        worker.players_ready.connect(self._on_players_ready)
        worker.finished.connect(self._on_dropdown_worker_finished)
        self._dropdown_worker = worker
        worker.start()

    def _on_players_ready(self, players: List[str]) -> None:
        self._last_players = list(players)
        self.players_ready.emit(players)

    def _resolve_games(self) -> List[GameData]:
        if self._source_selection == 0:
            return []
        if self._source_selection == 1:
            db = self._database_controller.get_active_database()
            return db.get_all_games() if db else []
        if self._source_selection == 2:
            panel = self._database_controller.get_panel_model()
            if not panel:
                return []
            result: List[GameData] = []
            for db in panel.get_all_database_models():
                result.extend(db.get_all_games())
            return result
        if self._source_selection in (3, 4) and self._get_selected_games_callback:
            try:
                active_only = self._source_selection == 3
                raw = self._get_selected_games_callback(active_only)
                return list(raw) if raw else []
            except Exception:
                return []
        return []

    def get_current_source_filenames(self) -> List[str]:
        """Return display names of the databases backing the current source selection."""
        if self._source_selection == 0:
            return []
        if self._source_selection == 1:
            db = self._database_controller.get_active_database()
            return [db.display_name] if db else []
        if self._source_selection == 2:
            panel = self._database_controller.get_panel_model()
            if not panel:
                return []
            return [db.display_name for db in panel.get_all_database_models()]
        if self._source_selection == 3:
            db = self._database_controller.get_active_database()
            return [db.display_name] if db else []
        if self._source_selection == 4:
            panel = self._database_controller.get_panel_model()
            if not panel:
                return []
            return [db.display_name for db in panel.get_all_database_models()]
        return []

    def _cancel_dropdown_worker(self) -> None:
        if self._dropdown_worker:
            try:
                if self._dropdown_worker.isRunning():
                    self._dropdown_worker.cancel()
                    self._dropdown_worker.finished.disconnect()
                    self._dropdown_worker = None
                    return
                self._dropdown_worker.finished.disconnect()
            except RuntimeError:
                pass
            self._dropdown_worker = None

    def _cancel_narrative_thread(self) -> None:
        if self._narrative_thread:
            try:
                if self._narrative_thread.isRunning():
                    self._narrative_thread.cancel()
                    self._narrative_thread.finished.disconnect()
                    self._narrative_thread = None
                    return
                self._narrative_thread.finished.disconnect()
            except RuntimeError:
                pass
            self._narrative_thread = None

    def _on_dropdown_worker_finished(self) -> None:
        try:
            if self._dropdown_worker:
                self._dropdown_worker.finished.disconnect()
        except RuntimeError:
            pass
        self._dropdown_worker = None

    def _on_narrative_finished(self) -> None:
        try:
            if self._narrative_thread:
                self._narrative_thread.finished.disconnect()
        except RuntimeError:
            pass
        self._narrative_thread = None

    def _connect_to_database_panel_model(self) -> None:
        panel_model = self._database_controller.get_panel_model()
        if not panel_model:
            return
        try:
            panel_model.active_database_changed.disconnect(self._on_active_database_changed)
        except (RuntimeError, TypeError):
            pass
        panel_model.active_database_changed.connect(self._on_active_database_changed)
        panel_model.database_added.connect(lambda *_: self._watch_database_models())
        self._watch_database_models()

    def _on_active_database_changed(self, database) -> None:
        """Reset player selection when the active database changes (sources 1 and 2 only)."""
        self._watch_database_models()
        if self._source_selection not in (1, 2):
            return
        self.clear_player_selection()
        games = self._resolve_games()
        self._start_dropdown_worker(games)

    def clear_player_selection(self) -> None:
        """Drop the selected player and everything derived from it; the view resets to match."""
        self._cancel_shallow_thread()
        self._current_player = ""
        self._player_explicit_selected = False
        self._clear_result_cache()
        self.player_selection_cleared.emit()

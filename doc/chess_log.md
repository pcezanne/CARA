# Chess Log

Human-authored move logging layer — player self-diagnosis, complementing CARA's engine-based classification. Players log up to three "moments" per game, answering the four questions of GM Noël Studer's 3x3 Method.

See also: `doc/chess_log_tab.md` for the Chess Log tab (Check Logs, the Narrative Summary, reports); `chess-log-design-doc.md` for the original design (historical: it describes CLAMP, CCT and charts, which are no longer in the app); `doc/chess_log_integrity.md` for the data-integrity audit (caching, write paths, findings).

## Storage format

`CARAChessLog` / `CARAChessLogInfo` / `CARAChessLogChecksum` PGN header triple (same gzip+base64 pattern as Annotations and Notes). Payload is JSON keyed by variation path (`encode_path` from `app/utils/pgn_variation_path.py`). One path = one moment; the 3-moment cap counts distinct non-empty path keys, not total entries (a 3x3 moment with four answers = 1 moment).

Chess Log writes only its own `CARAChessLog*` headers — it does **not** inject anything into `CARAGameTags`. The `has_chess_log_tags` field on `GameData` (set from the presence of `CARAChessLog` in the PGN at load time) drives the **Log** column in the database panel independently of any game-tag chip.

### CARA-namespaced PGN tags (all read-only in metadata view and model)

- `CARAAnalysisData` / `CARAAnalysisInfo` / `CARAAnalysisChecksum` — per-move engine data
- `CARAAnnotations` / `CARAAnnotationsInfo` / `CARAAnnotationsChecksum` — board drawing annotations
- `CARANotes` / `CARANotesInfo` / `CARANotesChecksum` — whole-game text notes
- `CARAChessLog` / `CARAChessLogInfo` / `CARAChessLogChecksum` — Chess Log moments
- `CARAGameTags` — whole-game chip tags (independent of Chess Log)

The Chess Log tags are handled like the other CARA tags (#97, approved by Philipp): `PgnFormatterService._remove_cara_tags` hides them from the PGN Notation pane (even with View → PGN header tags on) and from the PGN that AI Summary sends, and they are in the "heavy payload" skip-lists (`pgn_service._extract_game_data`, `game_data_header_sync._HEAVY_HEADER_TAGS`) so the base64 payload is not cached in `header_values`. Chess Log itself reads the headers of `game.pgn` via `chess.pgn`, never the filtered text, so the stored tags are untouched. Tests: `tests/services/test_chess_log_tags_hidden.py`.

## Vocabulary

"Moment" in all user-facing text; `tag`/`tagged` is acceptable in internal code. Avoids collision with `CARAGameTags` whole-game chips.

## Log column

`COL_LOG = 18` in `DatabaseModel` — shows `✓` for games where `has_chess_log_tags` is `True`. Sits between Annotated/Notes and Source DB in the column order. Backed by `"CARAChessLog": DatabaseModel.COL_LOG` in the metadata controller's header-tag map, so the column lights up whenever the PGN carries a `CARAChessLog` header.

Column width key: `"col_log"` in `ui.panels.database.table.column_widths` (all three theme files). Existing saved column profiles that predate `col_log` get it appended automatically (see `ColumnProfile.get_column_order`).

## The 3x3 Method

Chess Log has one method, GM Noël Studer's 3x3 Method. There is no method choice: no Chess Log Settings dialog, no Chess Log menu item for it and no setting (`chess_log.active_preset` is not read; an old saved value is left alone).

Its four Whys use GM Noël Studer's exact wording:
- "Why did I choose that move?"
- "Why is my move not ideal?"
- "Why is the better move better than my chosen move?"
- "What do I do in the future so this doesn't happen again?"

Storage keys: `Why1` / `Why2` / `Why3` / `Why4`, with `preset="3x3"` on every entry. These strings are defined once in `app/utils/chess_log_prompts.py` (`THREE_BY_THREE_PROMPTS` dict) and imported by `moment_dialog.py`, `show_tags_dialog.py`, and `chess_log_pdf_service.py`. `preset` stays in the stored entries and in the `(game, path_key, preset, cat)` keys so existing files and keys keep their shape; it is always `"3x3"` (`ChessLogStorageService.PRESET`).

### Moments of other presets are ignored

Games saved by earlier versions can hold CLAMP or CCT moments. They are **ignored, not deleted or migrated**:

- **Hidden everywhere.** `ChessLogStorageService.visible_paths` is the one filter that keeps only 3x3 entries (dropping paths left with none). `ChessLogController._resolved_view` applies it, so every getter (`get_tags_for_game`, `get_tags_for_current_game`, `get_entries_at_active_path`) returns 3x3 only; the Moves List icons, the Log column, Show Logged Moments, the exports, Check Logs, Show Shallow/Vague Logs, the Narrative Summary, the counts, the Player list and the three-moment warning all read through these, so none of them sees the old moments. `ChessLogStorageService.count_tags` (and so `has_moments` / `game.has_chess_log_tags`) counts 3x3 moments only: a game holding only old moments has no Log-column check.
- **Kept in the PGN.** `load_tags`, the controller's raw cache (`_cached_paths_data`, `_multi_cache`) and `store_tags` carry every entry through unchanged, so saving or editing a game writes the old moments back byte for byte. Logging or editing a 3x3 moment replaces only the 3x3 entries at that path.
- **Clear removes everything.** "Clear Chess Log for current game" writes an empty store, which removes the old moments too.
- **Log this moment** always opens the 3x3 dialog and never mentions other entries.

Tests: `tests/services/test_chess_log_storage_service.py::TestOtherPresetsAreIgnored`, `tests/controllers/test_chess_log_controller.py::TestOtherPresetsAreIgnored`, `tests/services/test_chess_log_stats_service.py::TestOtherPresetsAreIgnored`.

## Logging behavior

### "More than three moments?" nag

When a player tries to add a *new* path (a fresh moment, not re-logging an existing one) and the game already has ≥ 3 logged moments, a soft "Are you sure?" dialog fires. The nag fires **before** Log This Moment opens (checked in `DetailMovesListView._on_tag_moment` via `ChessLogController.should_confirm_extra_moment`) so the user is asked before investing typing effort.

Once shown, the nag is suppressed for:
- The rest of the session (`_nag_shown_this_session: bool`, global across all games).
- All future sessions for that specific game (`_nag_shown_by_game: Dict[int, bool]`, persisted in the `CARAChessLog` payload as `"nag_shown": true`).

Persistence: the flag is written with the game's next store (the moment being logged); if the nag is shown and declined, nothing is stored and the session flag alone suppresses it. Re-logging an existing path never counts as a new moment and never triggers the nag. Only 3x3 moments count: a path that holds only an ignored CLAMP/CCT entry is a new moment.

## User interface

### Entry point

Right-click a move in the Moves List → "Log this moment…". OK writes the moment into the game and marks the database unsaved; there is no separate Chess Log save step. Clear via Chess Log → "Clear Chess Log for current game" (`Ctrl+Shift+L`), which asks for confirmation first.

### Moves-list context menu structure (right-click on any move)

1. Column profile (submenu)
2. --- separator ---
3. Copy value
4. Edit Comments (conditional — only when clicking a Comment cell)
5. --- separator ---
6. Log this moment…
7. **Show Logged Moments** — opens `ShowTagsDialog` scoped to the current game, sorted by ply ascending. Enabled iff the game has at least one logged entry. Disabled with tooltip "No logged moments in this game." when the game has zero moments.
8. --- separator ---
9. Copy Table as CSV / TSV (4 actions)

### Show Logged Moments dialog

`app/views/dialogs/show_tags_dialog.py`, class `ShowTagsDialog`. Takes one game (`ShowTagsDialog(config, game, controller)`), opened only from the Moves List context menu; window title "Logged Moments". Its row order and data come from the shared builder `build_logged_moment_rows` (see "Export Logged Moments to PDF…" below). Each row represents one moment: board miniature and the four questions with their answers. All fields editable on open.

**Buffered editing** — OK persists changes to the in-memory cache via `replace_entries_at_path_for_game`; Cancel discards all edits. The game's header band (`White - Black Result (Date - N moves)`) is always shown above its rows. `ignore_shallow` and `ignore_text_hash` fields are transparently preserved through edits.

Rows whose entries carry `is_shallow=True` or `is_vague=True` render chip labels. `ShowTagsDialog` computes chip visibility per-row from stored entry flags and passes `show_ignore_checkbox=True` to `_TagRowWidget`. The "Shallow" chip (red) shows when `is_shallow`; the "Vague" chip (amber) shows when `is_vague`. Both chips are visible in `ShowTagsDialog` (from stored entry flags) and in `ShowShallowTagsDialog` (pre-stamped at dialog open from key membership). Chip colors and text from `ui.dialogs.shallow.labels.{shallow,vague_lesson}`; colors in theme files, text/tooltip in `config.json`.

**Chip-eligibility rule (B4)**: `Shallow` may only render on entries with `cat ∈ {Why1,Why2,Why3}`; `Vague` may only render on entries with `cat == "Why4"`. Legacy data that stored `is_shallow` on a Why4 entry, or `is_vague` on a Why1-3 entry, is ignored at render time — the chip never appears on the wrong answer.

**Chip placement**: chips render in a fixed-width column to the **right of the answer box**, top-aligned with the answer, with the Ignore checkbox stacked below the chip. The question line contains only the question text — no chip. A Why without a chip uses the full answer width. No ⚠️ triangle anywhere.

**Ignored entries (B10a)**: an entry with `ignore_shallow=True` and a matching `ignore_text_hash` renders its chip at 40% opacity with a ticked `☑ Ignore` checkbox in `ShowTagsDialog`. Unticking Ignore and clicking OK/Save clears all three stored fields (`ignore_shallow`, `ignore_text_hash`, and the chip flag `is_shallow`/`is_vague`). This is the only place a user can undo an Ignore without editing the answer text.

**Chip fade on edit (#67)**: the first edit to an answer's text starts a `QParallelAnimationGroup` + `QGraphicsOpacityEffect` animation that fades the chip (and the entire `chip_col_widget` containing the chip and Ignore checkbox) from opacity 1 → 0 over `ui.dialogs.show_tags.chip_fade_ms` milliseconds (default 500), then hides the widget. This is **display-only**: no verdict data is touched during editing. Data clearing still happens at Save via `clear_verdict_if_text_changed()` — which compares the current text against the text stored at dialog open. Consequence: if the user restores the exact original text before saving, the verdict (`is_shallow`/`is_vague`) is preserved and the chip reappears on reopen. The per-answer `_faded_cats` set prevents retriggering the animation on subsequent edits. Cancel discards all edits and the chip is back on reopen; Save with changed text removes the chip on reopen. Applies to both `ShowTagsDialog` and `ShowShallowTagsDialog` (shared `_TagRowWidget`).

**Export to PDF** button (left of the button row) exports on-screen rows WYSIWYG — including in-progress buffered edits — via `ChessLogPDFService`. Rows are paginated atomically (no row straddles a page break); each game's header is kept with its first row.

`_TagRowWidget.snapshot()` captures the live widget state into a `TagRowSnapshot` dataclass (`app/models/chess_log_snapshot.py`) used by the exporter. `TagRowSnapshot` carries: `best_move: Optional[chess.Move]` (default `None`) resolved at row-construction time via `resolve_best_move_for_path` (`app/utils/chess_log_best_move.py`); `shallow_cats` / `vague_cats` (frozensets of the answers that carry a chip) so the PDF renderer can draw chips without re-reading the entries list; and `is_flipped: bool` for WYSIWYG board orientation.

**Miniature board scale and arrows** — Chess Log review dialogs (Show Logged Moments and Check Logs) follow View → Miniature Boards → Chess Log (one surface for both). Scale presets: 1.0×, 1.25×, 1.5×, 1.75×, 2.0× (default 1.25× — no visible change for existing users). Arrow toggles: "Show Played Move" (yellow) and "Show Best Alternative Move" (reddish), both on by default. Scale and arrow settings are read once when each dialog opens (not live-updated, since both dialogs are modal `exec()`). The PDF export (`ChessLogPDFService`) deliberately ignores these settings and always renders both arrows at a fixed print-quality size, matching Game Report PDF behavior. The Chess Log submenu stays visible even when the Chess Log tab is hidden via View → Show/Hide, because its boards live in dialogs reached from the top-level Chess Log menu.

Each row's board thumbnail uses `MiniChessBoardWidget.set_played_and_best(played, best)`: played move in yellow, best move in reddish. The played arrow is suppressed when Show Played Move is off; the best arrow is suppressed when Show Best Alternative Move is off, when `best_move` is None, or when best equals played.

**Miniature board orientation** — each row's board is oriented so the **mover at the logged ply** is at the bottom. Orientation is derived per row from `pre_board.turn` inside `node_info()` (`app/views/dialogs/_tag_row_helpers.py`): `mover_is_black = pre_board.turn == chess.BLACK`. No player-selection dependency — works correctly on first open and for right-click Show Logged Moments. Independent of the main detail board's flip toggle.

### "Export Logged Moments to PDF…"

Chess Log menu item (after "Clear Chess Log for current game", no shortcut or icon). It replaced the all-games Show Logged Moments dialog (#106); the PDF is the part worth keeping, e.g. to send to a coach. Handler: `MainWindow._export_logged_moments_pdf`:

- No active database → status bar "No active database". No game with `has_chess_log_tags` → "No logged games in the active database". Games present but `build_logged_moment_groups` returns no rows (every moment an orphan) → "No logged moments could be located in the active database". None of these opens a file dialog (the groups are built before it).
- Otherwise `QFileDialog.getSaveFileName` (same title, default file name and filter as the dialog's Export to PDF); Cancel does nothing. The groups from `build_logged_moment_groups(games, chess_log_controller)` go to `ChessLogPDFService.export_tags`. `export_tags` returns `False` on failure → `MessageDialog.show_warning(... "The PDF could not be written.")`; on success the status bar shows "Logged moments exported to PDF".
- Moments are read through `ChessLogController.get_tags_for_game`, so changes not yet saved to disk are included.

**Shared row builder** — `app/views/dialogs/logged_moments.py`, widget-free. `build_logged_moment_rows(game, controller)` returns `(rows, orphan_count)`: rows ordered by ply, each a `LoggedMomentRow` (move label, FEN, played move, best move via `resolve_best_move_for_path`, mover-at-ply orientation); moments whose path doesn't resolve are counted, not listed. `LoggedMomentRow.snapshot()` gives the `TagRowSnapshot` for the row as loaded, and `build_logged_moment_groups(games, controller)` returns the game-grouped `{"header", "rows"}` list for the exporter, skipping games with no displayable moments. `compose_entries` / `row_baseline` / `flagged_cats` hold the entry assembly that `_TagRowWidget.get_current_entries()` and `snapshot()` also call, with the widget's state in place of the loaded state. `ShowTagsDialog` builds its row widgets from `build_logged_moment_rows`, so the dialog and the menu export cannot drift: without unsaved edits `ShowTagsDialog._build_tag_groups()` equals `build_logged_moment_groups([game], controller)` (`tests/views/test_export_logged_moments_pdf_106.py`). The dialog's own Export to PDF and Copy to clipboard still use the widgets' current state, so they include unsaved edits.

### "Show Shallow/Vague Logs"

Chess Log menu item (after "Export Logged Moments to PDF…"): opens `ShowShallowTagsDialog` in **Saved mode**, showing all stored `is_shallow`/`is_vague` entries across the active database — no new AI call. Handler: `MainWindow._show_saved_shallow_logs`.

Differences from a live Check Logs run: window title is "Shallow/Vague Logs"; `classified_keys` is `frozenset()` (stale-clear Phase b and Phase c are both no-ops — **no `check_hash` or `_check_run` is written on Save**); `check_run_info` is `None` (the dialog reads `_check_run` per game at PDF-export time only). Shows a message box if no logged games exist, and a different message box if no checked entries are found (checked = has `check_hash`, `is_shallow`/`is_vague`, or honoured `ignore_shallow`). The unchecked-notes banner (notes without a valid `check_hash`) is shown only in Saved mode — never during a live Check Logs run.

### Moves List highlight

Chess Log menu → "Highlight Logged Moments in Moves List" (checkable toggle): when on, moves that have at least one logged entry in the current game's in-memory cache render a themed "logged moment" icon (`app/resources/icons/chess_log_moment.svg`) to the **left** of the move text in the Moves List. Returned via `Qt.DecorationRole` on `COL_WHITE` / `COL_BLACK`; Qt's default delegate handles the left-of-text placement — no custom delegate. Tinting follows the Moves List's own theme colors (normal move-text color on regular rows; `active_move.text_color` on the current-move row; `selection_text_color` via the icon's `QIcon.Mode.Selected` pixmap when a row is selected), rebuilt from `ChessLogMomentIconProvider` on each theme change. The state is persisted to `user_settings.json` under `chess_log_settings.highlight_chess_log_moves_in_list` and restored on startup. The highlight is applied by `MovesListModel.set_highlight_chess_log_moves` and refreshed automatically via `notify_chess_log_changed` whenever Chess Log entries are added, saved, or cleared.

**No emoji on Chess Log surfaces.** All Chess Log indicators that would otherwise be pictographic characters ship as themed SVGs loaded through `app/utils/themed_icon.py`, so they recolor with the active theme and render identically across platforms.

## Dialog theming

`MomentDialog`, `ShowTagsDialog`, and `ShowShallowTagsDialog` use separate config namespaces. `MomentDialog` uses `ui.dialogs.moment`; `ShowTagsDialog` and `ShowShallowTagsDialog` use `ui.dialogs.show_tags` for font family/size and text-edit heights, and continue to use `ui.dialogs.moment` for colors (background, text, border, separator, inputs.background/border). All blocks exist in all three theme JSON files (`style_default`, `style_light`, `style_scholar`) with theme-appropriate `$_ref` tokens, so the dialogs repaint correctly when CARA's theme is changed.

Every color used in these dialogs' `setStyleSheet` calls must be read from config (via `dc.get(...)`) — **no hardcoded `rgb(…)` literals are permitted**.

All three dialogs are opened via `.exec()` (modal), so "repaint on next open" matches `BulkOperationsDialog`'s behavior; no theme-changed signal infrastructure is needed.

### MomentDialog layout

`MomentDialog` (the 3x3 dialog) is user-resizable via CARA's standard themed resize grip (`install_themed_dialog_resize_grip`). Dialog height is layout-driven; there is no fixed height. Spacing, margins and text-field minimum heights are theme-driven config under `ui.dialogs.moment` — specifically `layout.margins`, `layout.spacing`, `bottom_button_top_padding`, `buttons.spacing` and `three_by_three.edit_minimum_height`. All new sizing keys are registered in `_REQUIRED_CONFIG_KEY_PATHS` and present in all three theme files. 3x3 answer fields use equal stretch factors so they share vertical space when the dialog is enlarged.

### ShowTagsDialog / ShowShallowTagsDialog layout

Both dialogs render rows through the shared `_TagRowWidget`, which reads its font and height config from `ui.dialogs.show_tags.*`:

| Key | Default | Purpose |
| --- | --- | --- |
| `label_font_family` | `"Helvetica Neue"` | Row header + 3x3 prompt labels |
| `label_font_size` | `11` | Row header font size (scaled via `scale_font_size`) |
| `inputs.font_family` | `"Helvetica Neue"` | `_FitTextEdit` (why + 3x3 answers) |
| `inputs.font_size` | `11` | Text-edit font size (scaled) |
| `fit_min_lines` | `1` | Minimum visible lines for all answer boxes |
| `fit_max_lines` | `6` | Maximum visible lines before scrolling |

**Fit-to-text answer boxes**: answer fields use `_FitTextEdit` (a `QPlainTextEdit` subclass) that sizes itself to its content within `[fit_min_lines, fit_max_lines]`. Height updates on `contentsChanged` and on resize (so re-wrapping updates the box). Beyond `fit_max_lines`, the box stops growing and scrolls. The old static min-height approach is replaced. Font sizes use `QFont.setFont()` (not stylesheet px values) so they scale correctly on HiDPI displays. Both dialogs are user-resizable via `install_themed_dialog_resize_grip`. All six keys are registered in `_REQUIRED_CONFIG_KEY_PATHS` and verified in `tests/config/test_theme_coverage.py` (`_SHOW_TAGS_DIALOG_KEYS`). Fonts must not be read from the `moment` namespace — keep the two namespaces independent so tuning one dialog doesn't silently affect the other.

## Controller API

### ChessLogController helpers

- `game_has_any_tags() -> bool` — True iff the active game has a 3x3 moment.
- `add_moment_at_active_path(entries)` — appends a moment at the active path and **writes it into the game** through `_save_single_game`. Returns `False` when there was nothing to add or the write failed (the cache is then restored from the game; `DetailMovesListView._on_tag_moment` tells the user the moment was **not** saved).
- `clear_tags_for_current_game()` — removes every moment of the active game and writes that into the game. The caller asks first: `MainWindow._clear_chess_log_for_current_game` shows CARA's `ConfirmationDialog` and calls this only when confirmed. Returns `False` when there is no active game or the write failed.
- `replace_entries_at_path_for_game(game, path_key, preset, entries)` — stages entries for any `GameData` (routes to the active single-game cache or the multi-game cache). Only the dialog Saves and `commit_check_record` call it, and each follows it immediately with `save_games`, so nothing stays staged.
- `save_games(games, check_runs=None) -> Tuple[int, int]` — writes each game through `_save_single_game` (one `store_tags` call per game) and marks its database unsaved. `check_runs` maps a game to the `_check_run` to write with it. Returns `(n_saved, n_failed)`; a game that fails to write is restored from its stored state.
- `get_check_run_for_game(game)` — the `_check_run` stored with the game.

## Caching & Database-Switch

### Per-game cache keying

`ChessLogController` maintains several in-memory caches, all keyed by **`id(game)`** (Python object identity), not by `game.game_number`:

| Field | Purpose |
|---|---|
| `_cached_paths_data` / `_cached_game_id` | Single-slot cache for the currently active game |
| `_multi_cache: Dict[int, Dict[str, List[Dict]]]` | Inactive games loaded for ShowTagsDialog / ShowShallowTagsDialog (a mirror of what is stored in the game) |
| `_nag_shown_by_game: Dict[int, bool]` | Per-game session flag for the "more than three moments?" nag |
| `_cached_original_paths: Dict[int, Dict[str, List[Dict]]]` | On-disk snapshot captured at load; passed as `original_paths=` to the save-side orphan guard |
| `_resolved_cache: Dict[int, Tuple[int, str, Dict]]` | Memoized orphan-filtered view — `(write_version, pgn_blake2b_hex, resolved_dict)` |
| `_cache_version_by_game: Dict[int, int]` | Write counter per game; bumped by every cache write; reset to 0 on `_load_into_cache` |

**Why `id(game)` and not `game.game_number`?** Each database assigns `game_number` as a sequential integer starting at 1. Two databases can (and do in practice) produce `GameData` objects with identical `game_number` values. Using `id(game)` (the Python object's memory address) is collision-impossible because different objects have different identities, and the cache dicts hold references so GC cannot reuse the address while the entry lives.

### Database-switch behaviour

Every change is written into its game before the call returns, so the caches are mirrors of the games and hold nothing that is waiting to be saved. When the active game or the active database changes (`_on_active_game_changed`, `_on_active_database_changed`, connected through `_connect_to_database_panel_model()`), `_drop_all_caches()` forgets every game's copy (`_cached_paths_data`, `_cached_game_id`, `_cached_game`, `_multi_cache`, `_nag_shown_by_game`, `_cached_original_paths`, `_resolved_cache`, `_cache_version_by_game`); each is read from its game again when next needed. This also covers clipboard-clear, database-close and reload events. Chess Log changes mark their database unsaved and keep no separate state. CARA has no prompt on database close or quit (long-standing behavior, unchanged by #104), so unsaved Chess Log changes are lost then, like any other unsaved edit.

### Save model

There is one save step: a change is written into the game and marks its database unsaved, the same as saving a game's notes. Writing the database file is CARA's normal save.

**One write path.** `_save_single_game(game, check_run=None)` is the only code that writes a game. It is reached from:

- `add_moment_at_active_path` (Log this moment → OK) and `clear_tags_for_current_game` (after the confirmation);
- `save_games(games, check_runs=None)`, called by `ShowTagsDialog._on_save`, by `ShowShallowTagsDialog._on_save` (through `commit_check_record`) and by a finished Check Logs run (through `commit_check_record`).

A failed write restores that game's cache from the game (`_restore_from_game`) and returns `False`; no unsaved change is left behind. Each caller tells the user what was not saved: Log this moment says the moment was **not** saved, Clear says the Chess Log was **not** cleared, the dialogs show a warning and stay open.

**Dialog Save/Cancel semantics:**

- `ShowTagsDialog` (Show Logged Moments, one game): **Save** applies every changed row by calling `replace_entries_at_path_for_game` for each, then `save_games({game})`. **Cancel** (and the window close button) discards all row edits; nothing was written, so reject is a true no-op.
- `ShowShallowTagsDialog` (Check Logs / Show Shallow/Vague Logs): the dialog's **Save** writes only the user's own edits (Ignore toggles, changed answers; an edited answer loses its chip) through `commit_check_record` with no `classified_keys`. **Cancel** discards those edits; the run's recorded results stay. In saved mode Save also repairs a chip flag missing from storage (`make_row_decision` sets `force_write`), exactly as before #104. The one exception is `record_pending`: when recording a run failed, the dialog opens with a notice and its Save records the run again (it passes `classified_keys` and the run info).

**A Check Logs run records its own results.** `ChessLogTabController._finish_shallow_run`, where every finished run ends, calls `_record_check_run` **before** it emits `shallow_ready`. That builds the row decisions for the flagged rows (`build_row_decisions`, which uses `select_flagged_rows`, the same selection the dialog uses) and calls `commit_check_record` with the run's `shallow_keys`, `vague_keys`, `classified_keys` and run info. That writes what the dialog's Save with no edits wrote before #104: the verdict flags, `check_hash` stamps, stale-flag clears and `_check_run`. A run with no `classified_keys` records nothing. If recording fails the controller emits `check_record_failed(message, True)` first; the view shows the message in the results dialog (or in the Nothing Flagged message) and does not claim the results were recorded.

Every run end that has classified answers records them:

| Run ends | Path | Recorded |
|---|---|---|
| Finished, flags found | `shallow_ready` → `_finish_shallow_run` | yes, before the dialog opens |
| Finished, nothing flagged | same; the view shows a plain OK message | yes |
| Some notes unparsed (partial) | `shallow_partial`, then `shallow_ready` | yes, only the parsed answers |
| Run cancelled (new run, player or source changed) after the call returned | `ChessLogShallowThread` emits `shallow_salvaged` | yes, with no dialog (`_on_shallow_thread_salvaged`) |
| Unexpected error after the call returned | `shallow_salvaged`, then `shallow_failed` | yes, with no dialog |
| Finished after the tab moved on (stale generation) | `_on_shallow_thread_ready` → `_record_orphaned_run` | yes, with no dialog |
| Nothing could be read | `shallow_failed` only | nothing classified, nothing recorded |

If a salvaged or stale run cannot be recorded, `check_record_failed(message, False)` makes the view show a warning at once.

**Commit granularity**: `save_games([game])` calls `store_tags(game, full_cache_for_game)`, the whole game's moments in one call. Since every change is already written, the cache and the game never differ.

### Orphan path_keys

A **path_key** in a game's `CARAChessLog` payload is an **orphan** if its decoded path (e.g. `(99, 0)`) cannot be walked to a node in that game's current move tree. Orphans arise legitimately when moves are edited after a moment was logged, and also from the historical `game_number` collision bug.

Policy:
- **Load side**: `ChessLogStorageService.load_resolved_paths(game)` returns only the path_keys that resolve in the parsed chess game; orphans are logged at WARNING and excluded. `load_tags(game)` still returns the full dict byte-for-byte for save-time round-trip preservation.
- **Save side**: `ChessLogStorageService.store_tags(..., original_paths=...)` refuses to write **new** orphan path_keys (logged at ERROR) but passes through **pre-existing** orphan keys unchanged, so historical data is never silently destroyed. All production save paths route through `_save_single_game`, which supplies `original_paths=self._cached_original_paths.get(gid)`. After a successful save the snapshot is refreshed from disk via `load_tags(game)` — **not** from the `paths_data` dict just written — so a refused orphan stays "new" on the next save and is refused again.
- **Feature code (resolved view)**: `get_tags_for_current_game()`, `get_tags_for_game()`, and `should_confirm_extra_moment()` consume `_resolved_view(raw, game)` — an orphan-filtered copy memoized per `id(game)`. The memoization key is `(write_version, blake2b-16 hash of game.pgn)`. The content hash (not `len(pgn)`) is used so same-length move substitutions (e.g. `Nf3` → `Nc3`) also invalidate the cache. The method always returns a **shallow copy** of the memoized dict so caller mutation cannot corrupt the cache. Background service callers (narrative prompt, tab controller fallback) call `load_resolved_paths` directly — they read from disk and never see in-session edits, so the one-level disk filter is correct.
- **Display**: `ShowTagsDialog` and `ShowShallowTagsDialog` detect orphan rows by checking `move_label == path_key` (the fallback when `node_at_path` returns `None` in `_tag_row_helpers.node_info`), skip them silently, and append a single notice at the bottom of the dialog listing the count of unreachable moments.

## Single source of truth

Every piece of Chess Log data has exactly one owner. The rules (from #88):

1. **One owner.** Exactly one store holds the authoritative value, in memory and/or in the PGN.
2. **One write path.** Every change goes through one method of the owner.
3. **One read path.** Every reader goes through the owner's accessor.
4. **Derived data stays derived.** Caches, flags, counts and memoized views are computed from the owner on read, or invalidated by the owner's write method — never by the caller.
5. **What you see is what is stored.** There is no pending state, apart from a dialog's own unsaved edits; no view shows older or newer data than the game holds, and no view saves as a side effect.

Abbreviations: **CLC** = `ChessLogController`; **CLT** = `ChessLogTabController`; **CLSS** = `ChessLogStorageService`; **USS** = `UserSettingsService` (settings owner). Guard tests are named `Class.test` in the file shown; the files are listed under "Guard files" below.

| Data | Owner | Write path | Read path | Derived values → invalidated by | Views learn via | Guard tests |
|---|---|---|---|---|---|---|
| Logged moments | CLC: `_cached_paths_data` (active game) / `_multi_cache` (others); on disk, the `CARAChessLog` tag | `_write_store` (reached from `add_moment_at_active_path`, `replace_entries_at_path_for_game`, `clear_tags_for_current_game`); written into the game only by `_save_single_game`, which each of those paths reaches before it returns (`save_games` after `replace_entries_at_path_for_game`) | `get_tags_for_current_game`, `get_tags_for_game`, `get_entries_at_active_path`; background readers use `CLSS.load_resolved_paths` / `load_tags` | `_resolved_cache` (keyed by write version + PGN hash), `_cache_version_by_game`, `_cached_original_paths` → bumped by `_write_store`, refreshed by `_save_single_game` | `chess_log_changed(game)`; `metadata_updated` after a save of the active game | `TestWriteStoreIsOnlyMutationPath` (controller tests: store/clear callers, `_cached_paths_data`, `_multi_cache`, orphan removal); `TestSinglePayloadDecoder.test_decoder_is_called_from_exactly_one_place`; `TestNoDirectNotifications`; `TestChessLogControllerStoreIsPrivate` (owner guards) |
| `has_chess_log_tags` (and the Moves List icon / Log column) | CLC `_write_store` in memory; `CLSS.store_tags` / `clear_tags` after a write; `game_data_updates_for_header_tag` on load, which asks `CLSS.has_moments` | the three above, nowhere else | `game.has_chess_log_tags` | Log-column `dataChanged` on transition → `_write_store` | `chess_log_changed`; Moves List icon refresh for the active game | `TestWriteStoreIsOnlyMutationPath.test_has_chess_log_tags_assignment_only_in_allowlist`, `…test_load_tags_does_not_set_has_chess_log_tags`; `TestHeaderSyncChessLogFlag` |
| Entry flags: `is_shallow`, `is_vague`, `check_hash`, `ignore_shallow`, `ignore_text_hash` | The entry dicts inside the logged moments (same owner as the row above) | Built as copies in `ShowTagsDialog` / `ShowShallowTagsDialog`, committed through `replace_entries_at_path_for_game` + `save_games`; a Check Logs run's verdicts, `check_hash` stamps and stale-flag clears are committed only by `commit_check_record` (see the check-record row); `CLSS.make_entry` for new entries | `CLSS.entry_has_flag`, `is_entry_checked`, `is_entry_ignore_honoured`, `compute_check_hash` | Flags count as checked only while `check_hash` matches the text → recomputed on read | as for logged moments | `TestEntryFlagWritersAreTheEditPaths` (owner guards); `TestIsEntryChecked`, `TestComputeCheckHash`, `TestMakeEntryCheckHash` |
| Check record of a live Check Logs run (`check_hash` stamps, stale-flag clears, `_check_run`; #98, #104) | The entry dicts and payload above (no separate copy) | `commit_check_record` in `app/services/chess_log_check_record_service.py` — the only writer. Takes the rows' decisions, `classified_keys` and the run info; writes through CLC `replace_entries_at_path_for_game` and `save_games(games, check_runs)`, and returns a `CheckRecordResult` (`failed` counts games that could not be written). Two callers: `CLT._record_check_run` when a run finishes (rows from `build_row_decisions`, the same selection the dialog uses) and `ShowShallowTagsDialog._on_save` (the user's edited rows; it passes `classified_keys` only when `record_pending`). It is a service taking the controller, not a CLC method | `ChessLogStorageService.is_entry_checked`, `has_any_checked_answer`, `count_unchecked_answers` | Recorded only for answers in `classified_keys` (not Ignored, not unreadable, not edited in the dialog) | `chess_log_changed`; database marked unsaved by `_save_single_game` | `tests/test_chess_log_save_model_104.py`: a run's recording equals the golden output of the pre-#104 Save; `TestOwnerGuards98` (`tests/test_chess_log_clean_run_save_98.py`): `commit_check_record` is called from exactly the tab controller and the dialog; `check_hash` is assigned only by the service, `CLSS.make_entry` and `ShowTagsDialog` |
| `nag_shown` (per game) | CLC `_nag_shown_by_game` / the payload | `should_confirm_extra_moment` (session), written into the game by `_save_single_game` | `CLSS.load_nag_shown` at `_load_into_cache` | none | none | `TestChessLogControllerStoreIsPrivate.test_nag_flag_written_only_by_load_and_confirm` |
| `_check_run` (model, date of the last Check Logs run) | The payload | `save_games(games, check_runs)` → `_save_single_game(game, check_run)`, called only with a run's info by `commit_check_record`; with no `check_run`, `store_tags` keeps the one already stored | `get_check_run_for_game` (reads `CLSS.load_check_run`) | none | none | `TestCheckRunReadThroughController.test_no_view_calls_storage_load_check_run` |
| Narrative Summary text, flags, usage, counts, model label, timestamp | CLT `_cached_narrative*` | `_on_narrative_thread_ready` / `_on_narrative_thread_failed`; cleared only by `_clear_result_cache` | `get_last_narrative_result`, `get_last_narrative_metadata` | Counts are computed from the request-time snapshot (`_narrative_request_games/_snapshot`), so they describe the same data as the text → cleared on source, player, colour or game-set change | `narrative_ready` / `narrative_failed`; `results_invalidated` | `TestTabStateIsWrittenByItsController`; `TestViewKeepsNoCopiesGuard`; `TestNarrativeCountsFromRequestSnapshot`; `TestThemeRebuildReadsFromController` |
| Check Logs session result (shallow keys, vague keys, usage, model label, timestamp) | CLT `_cached_shallow_*` / `_cached_vague_keys` | `_finish_shallow_run` (every finished run, including the no-notes run); cleared only by `_clear_result_cache`; saved flags are written by the dialog's Save through CLC | `get_last_shallow_result`, `get_cached_shallow_model_label`, `get_cached_shallow_timestamp` | none (a pair of frozensets, never `None`) | `shallow_ready` / `shallow_failed` / `shallow_partial`; `results_invalidated` | `TestTabStateIsWrittenByItsController`; `TestViewKeepsNoCopiesGuard.test_only_the_controller_clear_method_resets_results`; `TestNoNotesRunLeavesNothingStale`; `TestB4EmptyNotesPathLeavesControllerCacheStale` |
| Narrative model override | CLT `_narrative_model_override` | `set_narrative_model_override`; reset by `on_ai_settings_changed` when the provider changes | `get_narrative_model_override` | model list and default model are read live from USS | `ai_model_changed`, `ai_configured_changed` | `TestTabStateIsWrittenByItsController`; `test_chess_log_model_settings.py` |
| Chess Log AI timeout (#90) | USS: `chess_log.ai_timeout_seconds` | `CLT.set_narrative_timeout_seconds` → `update_chess_log_settings` | `CLT.get_narrative_timeout_seconds` (read live, config default when absent) | none | none; the view restores the spin box from the getter | `TestNoSharedKeyInChessLogCode`; `TestChessLogSettingsHaveOneWritePath` (owner guards) |
| Tokens limit | CLT `_narrative_token_limit` | `set_narrative_token_limit` | `get_narrative_token_limit` | none | none; the view restores the spin box from the getter | `TestB6TokensSpinNotRestored.test_default_limit_literal_defined_once`; `TestTabStateIsWrittenByItsController` |
| Chess Log settings (list highlight, AI timeout) | USS (`chess_log` section) | `update_chess_log_settings` | `get_chess_log()`; the tab controller reads AI settings live, holding no snapshot | none | `ai_settings_changed` | `TestB7AISettingsSnapshotStale.test_controller_has_no_user_settings_snapshot_attribute`; `TestChessLogSettingsHaveOneWritePath` |
| Chess Log tab state: source, player, colour filter, game set, player list | CLT: `_source_selection`, `_current_player` + `_player_explicit_selected`, `_color_filter`, `_last_game_set_key`, `_last_players`. The game set is not stored: `_resolve_games()` re-resolves it each time | `set_source_selection`, `set_player_selection`, `clear_player_selection`, `set_color_filter`; list from `_on_players_ready` | `get_source_selection`, `get_source_label`, `get_player_display_name`, `has_player_selected`, `get_last_players` | Results, narrative and Check Logs cache → `_clear_result_cache`; player list → dropped on source change | `players_ready`, `player_selection_cleared`, `results_invalidated`; a rebuilt view restores from the getters with signals blocked | `TestTabStateIsWrittenByItsController`; `TestViewKeepsNoCopiesGuard.test_export_methods_never_read_the_combo_boxes`; `TestColorFilterInvalidatesResults`; `TestB3PlayerComboSilentClear`; `TestThemeRebuildRestoresSelectors` |
| Mini-board options | USS (Philipp's settings; Chess Log reads them through one helper) | not written by Chess Log | `chess_log_miniboard_settings()` in `_tag_row_helpers.py` | defaults come from the settings owner's `normalize_*` functions | none | `TestChessLogMiniboardSettings` (helper used by both dialogs, no literal default scale) |
| Exports (Copy log text / HTML, PDF report, narrative PDF) | CLT for the narrative and the Check Logs section; CLC for the moments | none — they only read | `get_check_log_moments` (saved flags for the games in scope and the selected player), `get_last_narrative_result`, `get_player_display_name`, `get_source_description` | none | none | `TestThreeFormatsAgree`; `TestOnlySavedFlagsAreExported`; `TestExportScope`; `TestViewKeepsNoCopiesGuard` |
| Check Logs header counts | CLSS predicates `entry_has_flag` / `is_entry_checked`; CLC `get_shallow_vague_keys`, `count_unchecked_answers`; `compute_narrative_counts` in `chess_log_stats_service` | none — computed on read | the same accessors | computed from the stored flags every time | none | `TestExportScope.test_count_agrees_with_narrative_header`, `…test_agrees_with_show_shallow_vague_logs`; `TestIsEntryChecked`; `TestNarrativeCountsFromRequestSnapshot` |

**Guard files.** `tests/test_chess_log_owner_guards_88.py` (owner guards), `tests/test_chess_log_ssot_audit_88.py` (`TestB…`), `tests/test_chess_log_exports_91.py`, `tests/test_chess_log_ai_timeout_90.py`, `tests/controllers/test_chess_log_controller.py`, `tests/controllers/test_chess_log_changed_signal.py`, `tests/controllers/test_chess_log_tab_controller.py`, `tests/controllers/test_chess_log_model_settings.py`, `tests/services/test_chess_log_storage_service.py`, `tests/utils/test_game_data_header_sync_chess_log.py`, `tests/views/test_show_shallow_tags_dialog.py`, `tests/views/test_chess_log_miniboard_settings_helper.py`, `tests/test_chess_log_clean_run_save_98.py`.

**Adding data.** Any new piece of Chess Log data gets a row in this table and a guard test in `tests/test_chess_log_owner_guards_88.py` (or next to the owner's other tests) that fails when code outside the owner writes it or reads around the accessor. Decide the owner, the single write method and the accessor before writing a view; if a view needs a value after a rebuild, it reads it from the owner rather than keeping its own copy. Where a source-level guard is impractical, say why in the row.

### Moment text renderer (#93)

`app/services/chess_log_moment_renderer.py` is the one place a logged moment's copyable text is built, in both clipboard flavors (plain text and HTML). Callers: the Chess Log tab's "Copy log to clipboard" and Show Shallow/Vague Logs' "Copy to clipboard".

- Callers pass `MomentRef(game, path_key, preset)`; the renderer reads entries and flags through the controller's `get_tags_for_game` at render time and keeps no copy. Games appear in first-appearance order; moments within a game in ply order.
- Show Shallow/Vague Logs' copy always passes `entries_for=`, built from the dialog's own `_pending_entries(i)` — the same method Save uses — in both live and saved mode, so before Save the copy shows unsaved text edits and Ignore state exactly as Save would write them (an edited answer loses its marker, as Save drops its verdict). Its Export to PDF takes the same pending entries (`_build_tag_groups`: board from the row widget; entries, flags and Ignore state from `_pending_entries` through `moment_flags`), so a flag always belongs to the text beside it. The Chess Log tab copy and PDF use saved entries only.
- Whole moment is listed; flagged answers are marked after the answer text. 3x3 answers are labeled with their question text (`THREE_BY_THREE_PROMPTS`), e.g. `Why did I choose that move? ... [Shallow]`; a blank answer shows only the question. Markers: `[Shallow]`, `[Vague]`, both as `[Shallow] [Vague]`. The HTML flavor draws the same markers as chips.
- Saved flags only. An answer whose Ignore is honoured (`is_entry_ignore_honoured`, which also drops Ignore when the text changed since) is unmarked.
- The move comes from `_tag_row_helpers.node_info` (`32. g5` / `32… g5`). A moment whose move cannot be located reads "Unknown move" (`display_move_label`, also used for the tab's PDF rows); a path key is never printed.
- Guards: `tests/test_chess_log_moment_guards_93.py`.

## Change notification (`chess_log_changed`)

`ChessLogController` is a `QObject` and the only thing that announces Chess Log changes.
It emits `chess_log_changed(game)` from `_write_store` (Log, Clear, dialog edits) and from `_save_single_game` (after a successful write). A save of many
games emits once per game. Subscribers:

- **Moves List view** — refreshes tag icons when the changed game is the active game.
- **Chess Log tab controller** (`ChessLogTabController`) — one debounced
  (`_data_changed_debounce`) refresh of the player dropdown and, if a player is selected,
  a check of the game set (`_check_game_set_changed`, which clears the stored narrative and
  Check Logs results when the set of games changed, #77), using a fresh tag snapshot. The
  same debounce also fires on the open databases' `stats_relevant_data_change` (games
  added/removed/updated).

The Chess Log tab controller announces its own state to its view with `players_ready`,
`player_selection_cleared` and `results_invalidated`, the last emitted only by `_clear_result_cache`
(see "Single source of truth"). Callers must not notify views themselves; `tests/controllers/test_chess_log_changed_signal.py`
guards against it. `_save_single_game` still emits `metadata_updated`: the PGN and Metadata
views display the `CARAChessLog` tag it writes.

## Key files

- `app/services/chess_log_storage_service.py`
- `app/controllers/chess_log_controller.py`
- `app/views/dialogs/moment_dialog.py`
- `app/views/menus/chess_log_menu.py`
- `app/utils/chess_log_prompts.py` — `THREE_BY_THREE_PROMPTS` dict
- `app/utils/pgn_variation_path.py` — `encode_path`

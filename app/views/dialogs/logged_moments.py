"""Widget-free data layer for logged moments.

Single source for "what rows does a game's Logged Moments view show, in what
order, with what data".  Used by ``ShowTagsDialog`` (to build its row widgets)
and by Chess Log → Export Logged Moments to PDF… (which has no widgets), so
the on-screen dialog and the exported PDF cannot drift apart.

``compose_entries`` is the entry-assembly logic that ``_TagRowWidget`` runs on
its current widget state; the export runs it on the unedited state.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from io import StringIO
from typing import Any, Dict, Iterable, List, Optional, Tuple

import chess
import chess.pgn

from app.models.chess_log_snapshot import TagRowSnapshot
from app.services.chess_log_storage_service import ChessLogStorageService
from app.utils.chess_log_best_move import resolve_best_move_for_path
from app.utils.chess_log_preset_order import CCT_ORDER, CLAMP_ORDER
from app.utils.chess_log_prompts import THREE_BY_THREE_PROMPTS
from app.utils.pgn_variation_path import decode_path
from app.views.dialogs._tag_row_helpers import (
    game_header_text,
    node_info,
    ply_for_path,
)

PRESET_ORDER = ["CLAMP", "CCT", "3x3"]
THREE_BY_THREE_KEYS = list(THREE_BY_THREE_PROMPTS.keys())


def categories_for_preset(preset: str) -> List[str]:
    if preset == "CLAMP":
        return list(CLAMP_ORDER)
    if preset == "CCT":
        return list(CCT_ORDER)
    return []


@dataclass
class RowBaseline:
    """Flags preserved from a row's stored entries (what the row was loaded with)."""

    per_cat: Dict[str, Dict[str, Any]]
    ignore_shallow: bool
    is_shallow: bool
    is_vague: bool
    original_why_clamp_cct: str
    check_hash_clamp_cct: Optional[str]


def row_baseline(preset: str, entries: List[Dict[str, Any]]) -> RowBaseline:
    """Derive the preserved flags for one (path_key, preset) row's entries.

    For each entry, ignore_text_hash is validated against the stored why text;
    Ignore is dropped on mismatch.
    """
    per_cat: Dict[str, Dict[str, Any]] = {}
    for e in entries:
        cat = e.get("cat", "")
        why = (e.get("why") or "").strip()
        ignore_shallow = ChessLogStorageService.is_entry_ignore_honoured(e)
        per_cat[cat] = {
            "ignore_shallow": ignore_shallow,
            "ignore_text_hash": e.get("ignore_text_hash") if ignore_shallow else None,
            "is_shallow": bool(e.get("is_shallow", False)),
            "is_vague": bool(e.get("is_vague", False)),
            "original_why": why,
            "check_hash": e.get("check_hash"),
        }
    clamp_cct = bool(entries) and preset != "3x3"
    return RowBaseline(
        per_cat=per_cat,
        ignore_shallow=any(d.get("ignore_shallow", False) for d in per_cat.values()),
        is_shallow=any(bool(e.get("is_shallow")) for e in entries),
        is_vague=any(bool(e.get("is_vague")) for e in entries),
        original_why_clamp_cct=(entries[0].get("why") or "").strip() if clamp_cct else "",
        check_hash_clamp_cct=(
            next((e.get("check_hash") for e in entries if e.get("check_hash")), None)
            if clamp_cct else None
        ),
    )


def row_is_flagged(entries: List[Dict[str, Any]]) -> bool:
    """True when any entry carries a Shallow or Vague chip (row shows Ignore)."""
    return any(e.get("is_shallow") or e.get("is_vague") for e in entries)


def compose_entries(
    preset: str,
    baseline: RowBaseline,
    *,
    show_ignore_checkbox: bool,
    ignore_checked: bool,
    selected_cats: List[str],
    why: str,
    why_by_key: Dict[str, str],
    ignore_by_key: Dict[str, bool],
) -> List[Dict[str, Any]]:
    """Assemble entry dicts from a row's state.

    ``ignore_checked`` is the row-level Ignore checkbox (CLAMP/CCT; only read
    when ``show_ignore_checkbox``).  ``ignore_by_key`` holds the per-answer
    Ignore checkbox state for 3x3 answers that have one; answers without a
    checkbox keep their preserved flags.
    """
    ignore = ignore_checked if show_ignore_checkbox else baseline.ignore_shallow

    def _annotate(d: Dict[str, Any]) -> Dict[str, Any]:
        why_text = (d.get("why") or "").strip()
        if ignore:
            d["ignore_shallow"] = True
            if why_text:
                d["ignore_text_hash"] = hashlib.sha256(why_text.encode("utf-8")).hexdigest()
        if baseline.is_shallow:
            d["is_shallow"] = True
        if baseline.is_vague:
            d["is_vague"] = True
        # check_hash is never modified by this dialog — pass it through unchanged.
        if baseline.check_hash_clamp_cct:
            d["check_hash"] = baseline.check_hash_clamp_cct
        return d

    if preset == "3x3":
        result = []
        for key in THREE_BY_THREE_KEYS:
            text = (why_by_key.get(key) or "").strip()
            if not text:
                continue
            per_cat = baseline.per_cat.get(key, {})
            entry: Dict[str, Any] = {"preset": "3x3", "cat": key, "why": text}
            if key in ignore_by_key:
                # User-controlled Ignore checkbox for this answer
                if ignore_by_key[key]:
                    entry["ignore_shallow"] = True
                    entry["ignore_text_hash"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
                # unticked → clear only ignore flags; preserve is_shallow and is_vague
            elif per_cat.get("ignore_shallow"):
                # No checkbox for this answer → preserve original flags
                entry["ignore_shallow"] = True
                if per_cat.get("ignore_text_hash"):
                    entry["ignore_text_hash"] = per_cat["ignore_text_hash"]
            if per_cat.get("is_shallow") and key in ("Why1", "Why2", "Why3"):
                entry["is_shallow"] = True
            if per_cat.get("is_vague") and key == "Why4":
                entry["is_vague"] = True
            # check_hash is never modified by this dialog — pass it through unchanged.
            if per_cat.get("check_hash"):
                entry["check_hash"] = per_cat["check_hash"]
            entry = ChessLogStorageService.clear_verdict_if_text_changed(
                entry, per_cat.get("original_why", "")
            )
            result.append(entry)
        return result

    why = (why or "").strip()

    def _build(cat: str) -> Dict[str, Any]:
        return ChessLogStorageService.clear_verdict_if_text_changed(
            _annotate({"preset": preset, "cat": cat, "why": why}),
            baseline.original_why_clamp_cct,
        )

    if not selected_cats:
        # Zero boxes + why → cat="" entry; zero boxes + empty why → []
        # (intentional delete gesture).
        return [_build("")] if why else []
    return [_build(cat) for cat in selected_cats]


def flagged_cats(preset: str, baseline: RowBaseline) -> Tuple[frozenset, frozenset]:
    """Return ``(shallow_cats, vague_cats)`` for a 3x3 row; empty for CLAMP/CCT."""
    if preset != "3x3":
        return frozenset(), frozenset()
    shallow = frozenset(
        cat for cat, data in baseline.per_cat.items()
        if data.get("is_shallow") and cat in ("Why1", "Why2", "Why3")
    )
    vague = frozenset(
        cat for cat, data in baseline.per_cat.items()
        if data.get("is_vague") and cat == "Why4"
    )
    return shallow, vague


@dataclass
class LoggedMomentRow:
    """One displayed (path_key, preset) row of a game's logged moments."""

    path_key: str
    preset: str
    entries: List[Dict[str, Any]]
    move_label: str
    fen: Optional[str]
    played_move: Optional[chess.Move]
    best_move: Optional[chess.Move]
    is_flipped: bool

    @property
    def show_ignore(self) -> bool:
        return row_is_flagged(self.entries)

    def snapshot(self) -> TagRowSnapshot:
        """Snapshot of this row as loaded (no edits)."""
        baseline = row_baseline(self.preset, self.entries)
        show_ignore = self.show_ignore
        if self.preset == "3x3":
            ticked: List[str] = []
            # An answer has an Ignore checkbox when it shows a chip and the row
            # shows Ignore or the answer is already ignored.
            ignore_by_key = {
                k: d["ignore_shallow"] for k, d in baseline.per_cat.items()
                if ((d["is_shallow"] and k in ("Why1", "Why2", "Why3"))
                    or (d["is_vague"] and k == "Why4"))
                and (show_ignore or d["ignore_shallow"])
            }
            why_by_key = {e.get("cat", ""): e.get("why", "") for e in self.entries}
            why = ""
        else:
            ticked = [c for c in categories_for_preset(self.preset)
                      if c in {e.get("cat", "") for e in self.entries}]
            ignore_by_key = {}
            why_by_key = {}
            why = self.entries[0].get("why", "") if self.entries else ""
        entries = compose_entries(
            self.preset,
            baseline,
            show_ignore_checkbox=show_ignore,
            ignore_checked=baseline.ignore_shallow,
            selected_cats=ticked,
            why=why,
            why_by_key=why_by_key,
            ignore_by_key=ignore_by_key,
        )
        shallow_cats, vague_cats = flagged_cats(self.preset, baseline)
        return TagRowSnapshot(
            move_label=self.move_label,
            preset=self.preset,
            entries=entries,
            fen=self.fen or None,
            played_move=self.played_move,
            best_move=self.best_move,
            show_ignore=show_ignore,
            is_flipped=self.is_flipped,
            is_shallow=baseline.is_shallow,
            is_vague=baseline.is_vague,
            shallow_cats=shallow_cats,
            vague_cats=vague_cats,
        )


def parse_game_pgn(game_data) -> Optional[chess.pgn.Game]:
    try:
        pgn = getattr(game_data, "pgn", None)
        if not pgn:
            return None
        return chess.pgn.read_game(StringIO(pgn))
    except Exception:
        return None


def sorted_rows_for_game(
    pgn_game: Optional[chess.pgn.Game],
    tags: Dict[str, List[Dict[str, Any]]],
) -> List[Tuple[str, str, List[Dict[str, Any]]]]:
    """Return (path_key, preset, entries) tuples ordered by ply, then preset order."""
    preset_rank = {p: i for i, p in enumerate(PRESET_ORDER)}
    rows: List[Tuple[int, int, str, str, List[Dict[str, Any]]]] = []

    for path_key, all_entries in tags.items():
        if not all_entries:
            continue
        path = decode_path(path_key)
        if path is None:
            continue
        ply = ply_for_path(pgn_game, path)

        by_preset: Dict[str, List[Dict[str, Any]]] = {}
        for entry in all_entries:
            by_preset.setdefault(entry.get("preset", ""), []).append(entry)

        for preset, entries in by_preset.items():
            rows.append((ply, preset_rank.get(preset, len(PRESET_ORDER)), path_key, preset, entries))

    rows.sort(key=lambda r: (r[0], r[1]))
    return [(path_key, preset, entries) for _, _, path_key, preset, entries in rows]


def build_logged_moment_rows(game, controller) -> Tuple[List[LoggedMomentRow], int]:
    """Return ``(rows, orphan_count)`` for one game.

    Moments are read through ``controller.get_tags_for_game`` (so unsaved
    in-memory changes show).  Moments whose path does not resolve in the
    game's move tree are left out and counted as orphans.
    """
    pgn_game = parse_game_pgn(game)
    tags = controller.get_tags_for_game(game)
    rows: List[LoggedMomentRow] = []
    orphans = 0
    for path_key, preset, entries in sorted_rows_for_game(pgn_game, tags):
        fen, played_move, move_label, mover_is_black = node_info(pgn_game, path_key)
        if move_label == path_key:
            # Orphan: path does not resolve in this game's move tree (e.g. the
            # game's moves were edited after the moment was logged).  Never
            # display the raw dotted-integer path_key as a label.
            orphans += 1
            continue
        rows.append(LoggedMomentRow(
            path_key=path_key,
            preset=preset,
            entries=entries,
            move_label=move_label,
            fen=fen or None,
            played_move=played_move,
            best_move=resolve_best_move_for_path(game, path_key, played_move, pgn_game),
            is_flipped=mover_is_black,
        ))
    return rows, orphans


def build_logged_moment_groups(games: Iterable, controller) -> List[Dict[str, Any]]:
    """Game-grouped ``{"header", "rows"}`` dicts of TagRowSnapshots for export.

    Games with no displayable moments are skipped.  Same data the Logged
    Moments dialog shows for each game.
    """
    groups: List[Dict[str, Any]] = []
    for game in games:
        rows, _orphans = build_logged_moment_rows(game, controller)
        if rows:
            groups.append({
                "header": game_header_text(game),
                "rows": [r.snapshot() for r in rows],
            })
    return groups

"""Dialog for reviewing and editing one game's logged Chess Log moments."""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional, Tuple

import chess
import chess.pgn

from PyQt6.QtCore import QParallelAnimationGroup, QPropertyAnimation, QTimer, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class _FitTextEdit(QPlainTextEdit):
    """QPlainTextEdit that sizes itself to fit content (min/max in lines, scrolls beyond max)."""

    def __init__(self, *args, fit_min_lines: int = 1, fit_max_lines: int = 6, **kwargs):
        super().__init__(*args, **kwargs)
        self._fit_min_lines = fit_min_lines
        self._fit_max_lines = fit_max_lines
        self._updating_height = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.document().contentsChanged.connect(self._update_height)
        # Initial height — the base class sets text before we connected, so call now.
        self._update_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._updating_height:
            self._update_height()

    def _height_for_lines(self, n: int) -> int:
        self.ensurePolished()
        fm = self.fontMetrics()
        doc_margin = int(self.document().documentMargin())
        frame = self.frameWidth()
        return fm.lineSpacing() * n + doc_margin * 2 + frame * 2 + fm.descent() + 2

    def _update_height(self) -> None:
        if self._updating_height:
            return
        self._updating_height = True
        try:
            vp_w = self.viewport().width()
            self.document().setTextWidth(vp_w if vp_w > 0 else -1)
            # QPlainTextDocumentLayout.documentSize().height() returns visual line count
            line_count = max(1, int(self.document().size().height()))
            clamped = max(self._fit_min_lines, min(line_count, self._fit_max_lines))
            self.setFixedHeight(self._height_for_lines(clamped))
            policy = (
                Qt.ScrollBarPolicy.ScrollBarAsNeeded
                if line_count > self._fit_max_lines
                else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            self.setVerticalScrollBarPolicy(policy)
        finally:
            self._updating_height = False

from app.models.chess_log_snapshot import TagRowSnapshot
from app.services.chess_log_storage_service import ChessLogStorageService
from app.utils.chess_log_preset_order import CLAMP_ORDER, CCT_ORDER
from app.utils.chess_log_prompts import THREE_BY_THREE_PROMPTS as _3X3_PROMPTS
from app.views.dialogs._tag_row_helpers import (
    chess_log_miniboard_settings,
    game_header_text as _game_header_text,
    make_game_header as _make_game_header_band,
)
from app.views.dialogs.logged_moments import (
    PRESET_ORDER as _PRESET_ORDER,
    RowBaseline,
    build_logged_moment_rows,
    compose_entries,
    flagged_cats,
    row_baseline,
)
from app.views.dialogs.message_dialog import MessageDialog
from app.views.style.style_manager import StyleManager
from app.views.widgets.mini_chessboard_widget import MiniChessBoardWidget

_3X3_KEYS = list(_3X3_PROMPTS.keys())

# Base pixel size at 1× scale; multiply by scale_factor for the actual placeholder size.
# 163 px times the default Chess Log scale gives the original 204px placeholder.
_MINI_BOARD_BASE_PX = 163


def _normalize_entries(entries: List[Dict[str, Any]]) -> List[Tuple]:
    """(cat, why, ignore_shallow, ignore_text_hash, is_shallow, is_vague) tuples sorted for change detection."""
    return sorted(
        (
            e.get("cat", ""), e.get("why", ""),
            bool(e.get("ignore_shallow")), e.get("ignore_text_hash"),
            bool(e.get("is_shallow")), bool(e.get("is_vague")),
        )
        for e in entries
    )


class _TagRowWidget(QFrame):
    """One row in the Show Tags list — one (path_key, preset) pair, always editable.

    Emits ``edited`` (with 300ms debounce) whenever the user changes a
    checkbox, why-text, or the ignore checkbox, so live-edit callers can
    persist immediately.  ShowTagsDialog ignores this signal — it still
    batches on OK.

    Pass ``show_ignore_checkbox=True`` to render the Ignore checkbox (used
    by ShowShallowTagsDialog).  When False (default), the original
    moment-level ``ignore_shallow`` value is preserved transparently through
    ``get_current_entries()`` without exposing UI for it.
    """

    edited = pyqtSignal()

    def __init__(
        self,
        config: Dict[str, Any],
        preset: str,
        entries: List[Dict[str, Any]],
        move_label: str,
        fen: Optional[str],
        played_move: Optional[chess.Move],
        bg_rgb: List[int],
        text_color: List[int],
        show_ignore_checkbox: bool = False,
        best_move: Optional[chess.Move] = None,
        is_flipped: bool = False,
        scale_factor: Optional[float] = None,
        show_played: bool = True,
        show_best: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._preset = preset
        self._entries = entries
        self._config = config
        self._bg_rgb = bg_rgb
        self._text_color = text_color
        self._show_ignore_checkbox = show_ignore_checkbox
        if scale_factor is None:
            from app.utils.miniature_board_scales import CHESS_LOG, default_miniature_board_scales

            scale_factor = default_miniature_board_scales()[CHESS_LOG]
        self._scale_factor: float = float(scale_factor)
        self._show_played: bool = bool(show_played)
        self._show_best: bool = bool(show_best)

        # Per-entry preserved flags, keyed by cat (see logged_moments.row_baseline).
        baseline = row_baseline(preset, entries)
        self._preserved_per_cat: Dict[str, Dict[str, Any]] = baseline.per_cat
        # Original why text for CLAMP/CCT text-change detection (all entries share one why).
        self._original_why_clamp_cct: str = baseline.original_why_clamp_cct
        # check_hash for CLAMP/CCT (first non-None among entries).
        self._original_check_hash_clamp_cct: Optional[str] = baseline.check_hash_clamp_cct
        self._preserved_ignore_shallow: bool = baseline.ignore_shallow
        self._preserved_is_shallow: bool = baseline.is_shallow
        self._preserved_is_vague: bool = baseline.is_vague

        self._fen: Optional[str] = fen
        self._played_move: Optional[chess.Move] = played_move
        self._best_move: Optional[chess.Move] = best_move
        self._is_flipped: bool = is_flipped

        self._checkboxes: Dict[str, QCheckBox] = {}
        self._why_texts: Dict[str, QPlainTextEdit] = {}
        self._header_label: Optional[QLabel] = None
        self._ignore_check: Optional[QCheckBox] = None
        self._shallow_chip: Optional[QLabel] = None
        self._vague_chip: Optional[QLabel] = None
        # Per-answer Ignore checkboxes for 3x3 rows (keyed by Why cat name).
        self._ignore_checks: Dict[str, QCheckBox] = {}
        # Per-answer chips for 3x3 rows — used for real-time opacity updates.
        self._chips_per_cat: Dict[str, QLabel] = {}
        # Per-answer chip column container widgets — accessed by tests to check width.
        self._chip_col_widgets: Dict[str, QWidget] = {}
        # Keys that have already started their chip-fade (prevents re-triggering).
        self._faded_cats: set = set()

        self._edit_debounce = QTimer(self)
        self._edit_debounce.setSingleShot(True)
        self._edit_debounce.setInterval(300)
        self._edit_debounce.timeout.connect(self._emit_edited)

        self._load_font_config(config)
        self._setup(move_label, fen, played_move)

    def _load_font_config(self, config: Dict[str, Any]) -> None:
        from app.utils.font_utils import resolve_font_family, scale_font_size
        st = config.get("ui", {}).get("dialogs", {}).get("show_tags", {})
        self._label_font_family = resolve_font_family(st.get("label_font_family", "Helvetica Neue"))
        self._label_font_size = int(scale_font_size(st.get("label_font_size", 11)))
        st_inp = st.get("inputs", {})
        self._input_font_family = resolve_font_family(st_inp.get("font_family", "Helvetica Neue"))
        self._input_font_size = int(scale_font_size(st_inp.get("font_size", 11)))
        self._fit_min_lines = int(st.get("fit_min_lines", 1))
        self._fit_max_lines = int(st.get("fit_max_lines", 6))
        self._chip_fade_ms = int(st.get("chip_fade_ms", 500))

    def _make_chip(self, kind: str) -> QLabel:
        """Return a styled QLabel chip for 'shallow' or 'vague_lesson'."""
        defaults = {
            "shallow": ([185, 70, 70], [255, 255, 255], "Shallow"),
            "vague_lesson": ([195, 145, 55], [255, 255, 255], "Vague"),
        }
        def_bg, def_tc, def_text = defaults.get(kind, ([128, 128, 128], [255, 255, 255], kind))
        chip_cfg = (
            self._config.get("ui", {}).get("dialogs", {})
            .get("shallow", {}).get("labels", {}).get(kind, {})
        )
        bg = chip_cfg.get("background_color", def_bg)
        tc = chip_cfg.get("text_color", def_tc)
        text = chip_cfg.get("text", def_text)
        if kind == "shallow":
            tooltip_key = "tooltip_3x3" if self._preset == "3x3" else "tooltip_clamp_cct"
            tooltip = chip_cfg.get(tooltip_key, "")
        else:
            tooltip = chip_cfg.get("tooltip", "")
        lbl = QLabel(text)
        lbl.setFont(QFont(self._label_font_family, max(8, self._label_font_size - 1)))
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(
            f"background-color: rgb({bg[0]},{bg[1]},{bg[2]}); "
            f"color: rgb({tc[0]},{tc[1]},{tc[2]}); "
            f"border-radius: 3px; padding: 1px 5px; border: none;"
        )
        if tooltip:
            lbl.setToolTip(tooltip)
        return lbl

    def _setup(self, move_label: str, fen: Optional[str], played_move: Optional[chess.Move]) -> None:
        br, bg, bb = self._bg_rgb
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            f"background-color: rgb({br},{bg},{bb});"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(4)

        # Move label header row (label + optional Ignore checkbox)
        tr, tg, tb = self._text_color
        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        header = QLabel(move_label)
        header.setFont(QFont(self._label_font_family, self._label_font_size))
        header.setStyleSheet(f"color: rgb({tr},{tg},{tb}); font-weight: bold;")
        header_row.addWidget(header, 1)
        self._header_label = header

        # For CLAMP/CCT: chips stay on the move-header. For 3x3: chips move to
        # the per-answer question lines (rendered in the txt_col loop below).
        if self._preset != "3x3":
            if self._preserved_is_shallow:
                chip = self._make_chip("shallow")
                if self._preserved_ignore_shallow:
                    eff = QGraphicsOpacityEffect(chip); eff.setOpacity(0.4); chip.setGraphicsEffect(eff)
                header_row.addWidget(chip)
                self._shallow_chip = chip
            if self._preserved_is_vague:
                chip = self._make_chip("vague_lesson")
                if self._preserved_ignore_shallow:
                    eff = QGraphicsOpacityEffect(chip); eff.setOpacity(0.4); chip.setGraphicsEffect(eff)
                header_row.addWidget(chip)
                self._vague_chip = chip

        if self._show_ignore_checkbox and self._preset != "3x3":
            self._ignore_check = QCheckBox("Ignore")
            self._ignore_check.setChecked(self._preserved_ignore_shallow)
            self._ignore_check.setStyleSheet(f"color: rgb({tr},{tg},{tb});")
            self._ignore_check.stateChanged.connect(self._schedule_edited)
            self._ignore_check.stateChanged.connect(
                lambda st: self._update_clamp_cct_chip_opacity(bool(st))
            )
            header_row.addWidget(self._ignore_check)

        outer.addLayout(header_row)

        # Three-column row: board | checkboxes | text
        cols = QHBoxLayout()
        cols.setSpacing(10)
        outer.addLayout(cols)

        # Column 1: board miniature (played move arrow, scale from View → Miniature Boards → Chess Log)
        _ph_px = int(_MINI_BOARD_BASE_PX * self._scale_factor + 0.5)
        if fen:
            try:
                board_widget = MiniChessBoardWidget(
                    self._config,
                    fen,
                    is_flipped=self._is_flipped,
                    scale_factor=self._scale_factor,
                    embedded=True,
                )
                _played = played_move if self._show_played else None
                _best = self._best_move if self._show_best else None
                board_widget.set_played_and_best(_played, _best)
                cols.addWidget(board_widget, 0, Qt.AlignmentFlag.AlignTop)
            except Exception:
                ph = QLabel("Board\nunavailable")
                ph.setAlignment(Qt.AlignmentFlag.AlignCenter)
                ph.setFixedSize(_ph_px, _ph_px)
                ph.setStyleSheet(f"color: rgb({tr},{tg},{tb});")
                cols.addWidget(ph, 0, Qt.AlignmentFlag.AlignTop)
        else:
            ph = QLabel("")
            ph.setFixedSize(_ph_px, _ph_px)
            cols.addWidget(ph, 0, Qt.AlignmentFlag.AlignTop)

        # Column 2: checkboxes (blank for 3x3)
        cb_col = QVBoxLayout()
        cb_col.setSpacing(3)
        cb_col.setAlignment(Qt.AlignmentFlag.AlignTop)
        if self._preset != "3x3":
            ticked = {e.get("cat", "") for e in self._entries}
            cats = self._categories_for_preset()
            for cat in cats:
                cb = QCheckBox(cat)
                cb.setChecked(cat in ticked)
                cb.setStyleSheet(f"color: rgb({tr},{tg},{tb});")
                cb.stateChanged.connect(self._schedule_edited)
                cb_col.addWidget(cb)
                self._checkboxes[cat] = cb
        cols.addLayout(cb_col)

        # Column 3: text / notes (always editable).
        txt_col = QVBoxLayout()
        txt_col.setSpacing(4)
        txt_col.setAlignment(Qt.AlignmentFlag.AlignTop)
        if self._preset == "3x3":
            why_map = {e.get("cat", ""): e.get("why", "") for e in self._entries}

            # Fixed chip-column width: probe real widget sizeHints instead of
            # guessing with QFontMetrics + hand-tuned fudges.  The old formula
            # under-counted stylesheet padding and platform checkbox-indicator
            # sizes, clipping "Shallow" and "Ignore" on macOS (#58).
            _probe_shallow = self._make_chip("shallow")
            _probe_vague   = self._make_chip("vague_lesson")
            _probe_ignore  = QCheckBox("Ignore")
            _probe_ignore.setStyleSheet(f"color: rgb({tr},{tg},{tb});")
            for _pw in (_probe_shallow, _probe_vague, _probe_ignore):
                _pw.setParent(self)
                _pw.ensurePolished()
            _chip_col_w = max(
                _probe_shallow.sizeHint().width(),
                _probe_vague.sizeHint().width(),
                _probe_ignore.sizeHint().width(),
            ) + 4
            for _pw in (_probe_shallow, _probe_vague, _probe_ignore):
                _pw.setParent(None)
            del _probe_shallow, _probe_vague, _probe_ignore

            for key in _3X3_KEYS:
                per_cat = self._preserved_per_cat.get(key, {})
                has_shallow_chip = per_cat.get("is_shallow") and key in ("Why1", "Why2", "Why3")
                has_vague_chip = per_cat.get("is_vague") and key == "Why4"
                is_ignored = per_cat.get("ignore_shallow", False)

                # Question line: only the question label (no chip here).
                prompt_lbl = QLabel(_3X3_PROMPTS[key])
                prompt_lbl.setFont(QFont(self._label_font_family, max(8, self._label_font_size - 1)))
                prompt_lbl.setStyleSheet(f"color: rgb({tr},{tg},{tb}); font-style: italic;")
                prompt_lbl.setWordWrap(True)
                txt_col.addWidget(prompt_lbl)

                # Answer row: answer box (stretch) + optional fixed-width chip column.
                answer_row = QHBoxLayout()
                answer_row.setSpacing(6)

                te = _FitTextEdit(
                    why_map.get(key, ""),
                    fit_min_lines=self._fit_min_lines,
                    fit_max_lines=self._fit_max_lines,
                )
                te.setFont(QFont(self._input_font_family, self._input_font_size))
                self._style_text_widget(te)
                te.textChanged.connect(self._schedule_edited)
                answer_row.addWidget(te, 1, Qt.AlignmentFlag.AlignTop)
                self._why_texts[key] = te

                if has_shallow_chip or has_vague_chip:
                    chip_kind = "shallow" if has_shallow_chip else "vague_lesson"
                    chip = self._make_chip(chip_kind)
                    if is_ignored:
                        eff = QGraphicsOpacityEffect(chip)
                        eff.setOpacity(0.4)
                        chip.setGraphicsEffect(eff)
                    if has_shallow_chip:
                        self._shallow_chip = chip
                    else:
                        self._vague_chip = chip
                    self._chips_per_cat[key] = chip

                    chip_col = QVBoxLayout()
                    chip_col.setSpacing(4)
                    chip_col.setContentsMargins(0, 0, 0, 0)
                    chip_col.setAlignment(Qt.AlignmentFlag.AlignTop)
                    chip_col.addWidget(chip)

                    if self._show_ignore_checkbox or is_ignored:
                        ign_cb = QCheckBox("Ignore")
                        ign_cb.setChecked(is_ignored)
                        ign_cb.setStyleSheet(f"color: rgb({tr},{tg},{tb});")
                        ign_cb.stateChanged.connect(self._schedule_edited)
                        ign_cb.stateChanged.connect(
                            lambda st, k=key: self._set_chip_opacity(
                                self._chips_per_cat.get(k), bool(st)
                            )
                        )
                        chip_col.addWidget(ign_cb)
                        self._ignore_checks[key] = ign_cb

                    chip_col_widget = QWidget()
                    chip_col_widget.setLayout(chip_col)
                    chip.ensurePolished()
                    _actual_col_w = max(_chip_col_w, chip.sizeHint().width())
                    chip_col_widget.setFixedWidth(_actual_col_w)
                    self._chip_col_widgets[key] = chip_col_widget
                    answer_row.addWidget(chip_col_widget, 0, Qt.AlignmentFlag.AlignTop)
                    te.textChanged.connect(lambda k=key: self._start_chip_fade_3x3(k))

                txt_col.addLayout(answer_row)
        else:
            why_text = self._entries[0].get("why", "") if self._entries else ""
            te = _FitTextEdit(
                why_text,
                fit_min_lines=self._fit_min_lines,
                fit_max_lines=self._fit_max_lines,
            )
            te.setFont(QFont(self._input_font_family, self._input_font_size))
            self._style_text_widget(te)
            te.textChanged.connect(self._schedule_edited)
            txt_col.addWidget(te)
            self._why_texts["why"] = te
            if self._shallow_chip is not None or self._vague_chip is not None:
                te.textChanged.connect(self._start_chip_fade_clamp_cct)
        cols.addLayout(txt_col, 1)

    def _schedule_edited(self) -> None:
        """Restart the 300ms debounce timer on any input change."""
        self._edit_debounce.start()

    @pyqtSlot()
    def _emit_edited(self) -> None:
        self.edited.emit()

    @staticmethod
    def _set_chip_opacity(chip: Optional[QLabel], dim: bool) -> None:
        """Dim (opacity 0.4) or fully restore a chip widget in real time."""
        if chip is None:
            return
        if dim:
            eff = QGraphicsOpacityEffect(chip)
            eff.setOpacity(0.4)
            chip.setGraphicsEffect(eff)
        else:
            chip.setGraphicsEffect(None)

    def _update_clamp_cct_chip_opacity(self, dim: bool) -> None:
        for chip in filter(None, [self._shallow_chip, self._vague_chip]):
            self._set_chip_opacity(chip, dim)

    def _start_chip_fade_3x3(self, key: str) -> None:
        """Fade out the chip column for a 3x3 answer on first text change."""
        if key in self._faded_cats:
            return
        chip_col = self._chip_col_widgets.get(key)
        if chip_col is None:
            return
        self._faded_cats.add(key)
        self._run_fade([chip_col])

    def _start_chip_fade_clamp_cct(self) -> None:
        """Fade out CLAMP/CCT chip(s) and Ignore checkbox on first text change."""
        if "why" in self._faded_cats:
            return
        self._faded_cats.add("why")
        widgets = [w for w in (self._shallow_chip, self._vague_chip, self._ignore_check)
                   if w is not None]
        if widgets:
            self._run_fade(widgets)

    def _run_fade(self, widgets: list) -> None:
        """Animate each widget's opacity 1 → 0, then hide them all."""
        group = QParallelAnimationGroup(self)
        for w in widgets:
            eff = QGraphicsOpacityEffect(w)
            eff.setOpacity(1.0)
            w.setGraphicsEffect(eff)
            anim = QPropertyAnimation(eff, b"opacity")
            anim.setDuration(self._chip_fade_ms)
            anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            group.addAnimation(anim)
        ws = list(widgets)
        def _on_done():
            for widget in ws:
                try:
                    widget.hide()
                except RuntimeError:
                    pass
        group.finished.connect(_on_done)
        group.start()

    def _style_text_widget(self, te: QPlainTextEdit) -> None:
        tr, tg, tb = self._text_color
        dc = self._config.get("ui", {}).get("dialogs", {}).get("moment", {})
        inp = dc.get("inputs", {})
        ibg = inp.get("background_color", [30, 30, 35])
        ibr = inp.get("border_color", [60, 60, 65])
        te.setStyleSheet(
            f"color: rgb({tr},{tg},{tb}); "
            f"background-color: rgb({ibg[0]},{ibg[1]},{ibg[2]}); "
            f"border: 1px solid rgb({ibr[0]},{ibr[1]},{ibr[2]});"
        )

    def _categories_for_preset(self) -> List[str]:
        if self._preset == "CLAMP":
            return list(CLAMP_ORDER)
        if self._preset == "CCT":
            return list(CCT_ORDER)
        return []

    def _baseline(self) -> RowBaseline:
        return RowBaseline(
            per_cat=self._preserved_per_cat,
            ignore_shallow=self._preserved_ignore_shallow,
            is_shallow=self._preserved_is_shallow,
            is_vague=self._preserved_is_vague,
            original_why_clamp_cct=self._original_why_clamp_cct,
            check_hash_clamp_cct=self._original_check_hash_clamp_cct,
        )

    def get_current_entries(self) -> List[Dict[str, Any]]:
        """Return the current widget state as a list of entry dicts."""
        return compose_entries(
            self._preset,
            self._baseline(),
            show_ignore_checkbox=self._show_ignore_checkbox,
            ignore_checked=self._ignore_check is not None and self._ignore_check.isChecked(),
            selected_cats=[cat for cat, cb in self._checkboxes.items() if cb.isChecked()],
            why=self._why_texts.get("why", QPlainTextEdit()).toPlainText(),
            why_by_key={
                key: self._why_texts.get(key, QPlainTextEdit()).toPlainText()
                for key in _3X3_KEYS
            },
            ignore_by_key={k: cb.isChecked() for k, cb in self._ignore_checks.items()},
        )

    def snapshot(self):
        """Return current widget state as a TagRowSnapshot for PDF export."""
        shallow_cats, vague_cats = flagged_cats(self._preset, self._baseline())
        return TagRowSnapshot(
            move_label=self._header_label.text() if self._header_label else "",
            preset=self._preset,
            entries=self.get_current_entries(),
            fen=self._fen,
            played_move=self._played_move,
            best_move=self._best_move,
            show_ignore=self._show_ignore_checkbox,
            is_flipped=self._is_flipped,
            is_shallow=self._preserved_is_shallow,
            is_vague=self._preserved_is_vague,
            shallow_cats=shallow_cats,
            vague_cats=vague_cats,
        )


class ShowTagsDialog(QDialog):
    """Scrollable, editable list of one game's Chess Log moments.

    Rows (order, labels, boards, best moves, orphan filtering) come from
    ``logged_moments.build_logged_moment_rows`` — the same builder behind
    Chess Log → Export Logged Moments to PDF….

    Save persists all changes: calls ``controller.replace_entries_at_path_for_game``
    for each changed row then ``controller.save_games({game})`` to write
    game.pgn and mark the database unsaved.  Cancel and the window close button
    discard all edits.
    """

    def __init__(
        self,
        config: Dict[str, Any],
        game,
        controller,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._controller = controller
        self._game = game

        self._load_config()

        # Displayed rows only (orphans are left out and counted).
        self._rows, self._orphan_count = build_logged_moment_rows(game, controller)
        self._rows_data: List[Tuple[str, str, List[Dict[str, Any]]]] = [
            (r.path_key, r.preset, r.entries) for r in self._rows
        ]

        # Snapshot keyed by (path_key, preset)
        self._original_snapshot = {
            (pk, pr): list(entries) for pk, pr, entries in self._rows_data
        }
        self._row_widgets: List[_TagRowWidget] = []

        self._setup_ui()
        self.setWindowTitle("Logged Moments")

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------

    def _load_config(self) -> None:
        dc = self.config.get("ui", {}).get("dialogs", {}).get("moment", {})
        self._bg_rgb = dc.get("background_color", [40, 40, 45])
        self._border_rgb = dc.get("border_color", [60, 60, 65])
        self._text_color_rgb = dc.get("text_color", [200, 200, 200])
        self._separator_rgb = dc.get("separator_color", [70, 70, 75])
        self._button_width = dc.get("button_width", 100)
        self._button_height = dc.get("button_height", 28)
        st = self.config.get("ui", {}).get("dialogs", {}).get("show_tags", {})
        self._btn_save_label = st.get("button_save", "Save")
        self._btn_cancel_label = st.get("button_cancel", "Cancel")

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _make_separator(self) -> QFrame:
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Plain)
        sep.setFixedHeight(1)
        sr, sg, sb = self._separator_rgb
        sep.setStyleSheet(f"background-color: rgb({sr},{sg},{sb}); border: none;")
        return sep

    def _make_game_header(self, game, is_first: bool = False) -> QWidget:
        return _make_game_header_band(self.config, _game_header_text(game), is_first)

    def _setup_ui(self) -> None:
        # Read Chess Log display settings once (scale + arrow toggles).
        _board_scale, _show_played, _show_best = chess_log_miniboard_settings()

        br, bg, bb = self._bg_rgb
        self.setStyleSheet(
            f"QDialog {{ background-color: rgb({br},{bg},{bb}); }}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        if not self._rows and not self._orphan_count:
            lbl = QLabel("No logged moments found.")
            tr, tg, tb = self._text_color_rgb
            lbl.setStyleSheet(f"color: rgb({tr},{tg},{tb});")
            root.addWidget(lbl)
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll.setFrameShape(QFrame.Shape.NoFrame)

            content = QWidget()
            self._rows_layout = QVBoxLayout(content)
            self._rows_layout.setSpacing(0)
            self._rows_layout.setContentsMargins(0, 0, 0, 0)
            self._rows_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

            if self._rows:
                self._rows_layout.addWidget(self._make_game_header(self._game, is_first=True))

            for row in self._rows:
                if self._row_widgets:
                    self._rows_layout.addWidget(self._make_separator())

                row_widget = _TagRowWidget(
                    self.config,
                    row.preset,
                    row.entries,
                    row.move_label,
                    row.fen,
                    row.played_move,
                    self._bg_rgb,
                    self._text_color_rgb,
                    show_ignore_checkbox=row.show_ignore,
                    best_move=row.best_move,
                    is_flipped=row.is_flipped,
                    scale_factor=_board_scale,
                    show_played=_show_played,
                    show_best=_show_best,
                )
                self._rows_layout.addWidget(row_widget)
                self._row_widgets.append(row_widget)

            orphan_count = self._orphan_count
            if orphan_count > 0:
                s = "s" if orphan_count != 1 else ""
                notice = QLabel(
                    f"Note: {orphan_count} logged moment{s} could not be located "
                    f"— the game's moves may have been edited after logging."
                )
                tr, tg, tb = self._text_color_rgb
                notice.setStyleSheet(
                    f"color: rgb({tr},{tg},{tb}); padding: 4px 0px;"
                )
                notice.setWordWrap(True)
                self._rows_layout.addWidget(notice)

            self._rows_layout.addStretch(1)
            scroll.setWidget(content)

            StyleManager.style_scroll_area(
                scroll,
                self.config,
                self._bg_rgb,
                self._border_rgb,
                border_radius=0,
                include_scroll_area_border=False,
            )

            screen = self.screen()
            if screen:
                max_h = int(screen.availableGeometry().height() * 0.85)
            else:
                max_h = 800
            scroll.setMinimumHeight(min(400, max_h))
            scroll.setMaximumHeight(max_h)
            root.addWidget(scroll)

        # Button bar: [Copy to clipboard] [Export to PDF]  stretch  Cancel | Save
        btn_row = QHBoxLayout()

        has_rows = bool(self._rows)

        self._copy_clipboard_btn = QPushButton("Copy to clipboard")
        self._copy_clipboard_btn.setAutoDefault(False)
        self._copy_clipboard_btn.setFixedHeight(self._button_height)
        self._copy_clipboard_btn.setEnabled(has_rows)
        self._copy_clipboard_btn.clicked.connect(self._on_copy_to_clipboard)
        btn_row.addWidget(self._copy_clipboard_btn)

        btn_row.addSpacing(6)

        self._export_pdf_btn = QPushButton("Export to PDF")
        self._export_pdf_btn.setAutoDefault(False)
        self._export_pdf_btn.setFixedHeight(self._button_height)
        self._export_pdf_btn.setEnabled(has_rows)
        self._export_pdf_btn.clicked.connect(self._on_export_pdf)
        btn_row.addWidget(self._export_pdf_btn)

        btn_row.addStretch(1)

        self._cancel_btn = QPushButton(self._btn_cancel_label)
        self._cancel_btn.setAutoDefault(False)
        self._cancel_btn.setFixedSize(self._button_width, self._button_height)
        self._cancel_btn.clicked.connect(self.reject)

        self._save_btn = QPushButton(self._btn_save_label)
        self._save_btn.setDefault(True)
        self._save_btn.setAutoDefault(True)
        self._save_btn.setFixedSize(self._button_width, self._button_height)
        self._save_btn.clicked.connect(self._on_save)

        btn_row.addWidget(self._cancel_btn)
        btn_row.addSpacing(6)
        btn_row.addWidget(self._save_btn)
        root.addLayout(btn_row)

        StyleManager.style_buttons(
            [self._copy_clipboard_btn, self._export_pdf_btn, self._cancel_btn, self._save_btn],
            self.config,
            self._bg_rgb,
            self._border_rgb,
        )

        self.setMinimumWidth(800)
        from app.views.widgets.themed_dialog_size_grip import install_themed_dialog_resize_grip
        install_themed_dialog_resize_grip(self, self.config)

    # ------------------------------------------------------------------
    # Button handlers
    # ------------------------------------------------------------------

    def _on_save(self) -> None:
        affected_games = set()
        for row, row_widget in zip(self._rows, self._row_widgets):
            new_entries = row_widget.get_current_entries()
            original = self._original_snapshot.get((row.path_key, row.preset), [])
            if _normalize_entries(new_entries) != _normalize_entries(original):
                self._controller.replace_entries_at_path_for_game(
                    self._game, row.path_key, row.preset, new_entries
                )
                affected_games.add(self._game)
        if affected_games:
            _saved, failed = self._controller.save_games(affected_games)
            if failed:
                s = "" if failed == 1 else "s"
                MessageDialog.show_warning(
                    self.config, "Chess Log",
                    f"{failed} game{s} could not be saved; the changes in "
                    f"{'it' if failed == 1 else 'them'} were not kept. "
                    "Check the row text and press Save again.",
                    self,
                )
                return
        self.accept()

    def _on_copy_to_clipboard(self) -> None:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QMimeData
        from app.services.chess_log_html_service import ChessLogHTMLService
        tag_groups = self._build_tag_groups()
        svc = ChessLogHTMLService(self.config)
        mime = QMimeData()
        mime.setHtml(svc.logged_moments_html(tag_groups))
        mime.setText(svc.logged_moments_plain(tag_groups))
        QApplication.clipboard().setMimeData(mime)

    def _build_tag_groups(self):
        """Build the game-grouped TagRowSnapshot list from current widget state."""
        if not self._row_widgets:
            return []
        return [{
            "header": _game_header_text(self._game),
            "rows": [w.snapshot() for w in self._row_widgets],
        }]

    def _on_export_pdf(self) -> None:
        from pathlib import Path
        from PyQt6.QtWidgets import QFileDialog
        from app.services.chess_log_pdf_service import (
            ChessLogPDFService,
            default_chess_log_tags_pdf_filename,
        )
        suggested = default_chess_log_tags_pdf_filename()
        path, _ = QFileDialog.getSaveFileName(
            self, "Export to PDF", suggested, "PDF Files (*.pdf)"
        )
        if not path:
            return

        ChessLogPDFService(self.config).export_tags(Path(path), self._build_tag_groups())

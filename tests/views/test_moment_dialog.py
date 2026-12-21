"""Tests for MomentDialog: logging a moment with the 3x3 Method."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _qt_starts_cleanly() -> bool:
    """Return True if QApplication can be created in this environment."""
    probe = (
        "import os; os.environ.setdefault('QT_QPA_PLATFORM','offscreen'); "
        "from PyQt6.QtWidgets import QApplication; a = QApplication([]); print('ok')"
    )
    try:
        result = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            timeout=10,
            cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
        )
        return result.returncode == 0 and b"ok" in result.stdout
    except Exception:
        return False


_QT_OK = _qt_starts_cleanly()
requires_qt = unittest.skipUnless(_QT_OK, "Qt platform plugin unavailable in this environment")

if _QT_OK:
    from PyQt6.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication(sys.argv[:1])


def _make(move_number=5, san="Nf3", is_white=True, existing_entries=None):
    from app.views.dialogs.moment_dialog import MomentDialog
    return MomentDialog({}, move_number, san, is_white, existing_entries)


@requires_qt
class TestThreeByThreePreset(unittest.TestCase):
    def test_all_four_whys_filled(self):
        dlg = _make()
        answers = ["I wanted to attack", "It lost a tempo", "Engine moves centrally", "Check for pins first"]
        for (key, edit), answer in zip(dlg._threexthree_edits, answers):
            edit.setPlainText(answer)
        entries = dlg.get_entries()
        self.assertEqual(len(entries), 4)
        self.assertEqual([e["cat"] for e in entries], ["Why1", "Why2", "Why3", "Why4"])
        self.assertEqual([e["why"] for e in entries], answers)
        self.assertTrue(all(e["preset"] == "3x3" for e in entries))

    def test_partial_whys_skips_empty(self):
        dlg = _make()
        dlg._threexthree_edits[0][1].setPlainText("I wanted to attack")
        dlg._threexthree_edits[1][1].setPlainText("")
        dlg._threexthree_edits[2][1].setPlainText("")
        dlg._threexthree_edits[3][1].setPlainText("Slow down in sharp positions")
        entries = dlg.get_entries()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["cat"], "Why1")
        self.assertEqual(entries[1]["cat"], "Why4")

    def test_all_empty_returns_empty_list(self):
        dlg = _make()
        self.assertEqual(dlg.get_entries(), [])

    def test_ordering_why1_through_why4(self):
        dlg = _make()
        for _, edit in dlg._threexthree_edits:
            edit.setPlainText("answer")
        entries = dlg.get_entries()
        self.assertEqual([e["cat"] for e in entries], ["Why1", "Why2", "Why3", "Why4"])


@requires_qt
class TestOnlyThreeByThree(unittest.TestCase):
    """The dialog has no Method choice: it always shows the four 3x3 questions."""

    def test_dialog_takes_no_preset_argument(self):
        import inspect
        from app.views.dialogs.moment_dialog import MomentDialog
        self.assertNotIn("active_preset", inspect.signature(MomentDialog.__init__).parameters)
        self.assertNotIn("active_preset", inspect.signature(MomentDialog.tag_moment).parameters)

    def test_shows_four_questions_and_no_chips(self):
        from PyQt6.QtWidgets import QPushButton
        dlg = _make()
        self.assertEqual([k for k, _ in dlg._threexthree_edits], ["Why1", "Why2", "Why3", "Why4"])
        checkable = [b for b in dlg.findChildren(QPushButton) if b.isCheckable()]
        self.assertEqual(checkable, [])
        self.assertFalse(hasattr(dlg, "_chip_buttons"))
        self.assertFalse(hasattr(dlg, "_why_edit"))

    def test_existing_3x3_answers_are_prefilled(self):
        existing = [
            {"preset": "3x3", "cat": "Why2", "why": "It lost a tempo"},
            {"preset": "3x3", "cat": "Why4", "why": "Check for pins"},
        ]
        dlg = _make(existing_entries=existing)
        texts = {k: e.toPlainText() for k, e in dlg._threexthree_edits}
        self.assertEqual(texts, {"Why1": "", "Why2": "It lost a tempo", "Why3": "", "Why4": "Check for pins"})

    def test_other_presets_are_not_shown_or_mentioned(self):
        from PyQt6.QtWidgets import QLabel
        existing = [
            {"preset": "CLAMP", "cat": "M", "why": "old clamp note"},
            {"preset": "CCT", "cat": "Checks", "why": "old cct note"},
            {"preset": "3x3", "cat": "Why1", "why": "kept"},
        ]
        dlg = _make(existing_entries=existing)
        label_texts = [l.text() for l in dlg.findChildren(QLabel)]
        self.assertFalse([t for t in label_texts if "Also logged" in t])
        self.assertFalse([t for t in label_texts if "CLAMP" in t or "CCT" in t])
        # Nothing from the other presets leaks into the answers either.
        self.assertEqual([e["why"] for e in dlg.get_entries()], ["kept"])

    def test_tag_moment_factory_passes_no_preset(self):
        from app.views.dialogs.moment_dialog import MomentDialog
        from unittest.mock import patch
        with patch.object(MomentDialog, "exec", return_value=0):
            self.assertIsNone(MomentDialog.tag_moment({}, 1, "e4", True, None))


@requires_qt
class TestMomentDialogConventions(unittest.TestCase):
    """CARA dialog conventions: resize grip, no fixed heights, config-driven spacing."""

    def test_resize_grip_installed(self):
        dlg = _make()
        self.assertTrue(hasattr(dlg, "_cara_themed_resize_grip"))

    def test_dialog_height_not_fixed(self):
        dlg = _make()
        self.assertEqual(dlg.maximumHeight(), 16777215)


@requires_qt
class TestScrollbarStyling(unittest.TestCase):
    """All QTextEdits in MomentDialog must receive scrollbar styling."""

    def test_threexthree_edits_receive_scrollbar_styling(self):
        from unittest.mock import patch
        with patch("app.views.dialogs.moment_dialog.StyleManager.style_text_edit_scrollbar") as mock:
            dlg = _make()
        self.assertEqual(mock.call_count, 4)
        called_widgets = [call.args[0] for call in mock.call_args_list]
        for _, edit in dlg._threexthree_edits:
            self.assertIn(edit, called_widgets)

    def test_3x3_edit_min_height_from_config(self):
        from app.views.dialogs.moment_dialog import MomentDialog
        dlg = _make()
        for _, edit in dlg._threexthree_edits:
            computed = (
                dlg._three_by_three_visible_lines * edit.fontMetrics().lineSpacing()
                + 2 * int(edit.document().documentMargin())
                + 2 * MomentDialog._TEXTEDIT_PADDING_VERTICAL
                + 2 * int(dlg._input_border_width)
            )
            self.assertEqual(edit.minimumHeight(), max(dlg._three_by_three_edit_min_height, computed))


@requires_qt
class TestMomentDialogThemeColors(unittest.TestCase):
    """MomentDialog must read its settings from config, not use hardcoded literals."""

    def _make_themed(self, extra_config: dict):
        from app.views.dialogs.moment_dialog import MomentDialog
        config = {"ui": {"dialogs": {"moment": extra_config}, "styles": {}}}
        return MomentDialog(config, 1, "e4", True)

    def test_window_title_prefix_from_config(self):
        dlg = self._make_themed({"title": "My custom prefix"})
        self.assertIn("My custom prefix", dlg.windowTitle())

    def test_window_title_names_the_move_and_color(self):
        dlg = _make(move_number=12, san="Qh5", is_white=False)
        self.assertIn("12… Qh5", dlg.windowTitle())
        self.assertIn("Black", dlg.windowTitle())

    def test_label_color_from_config(self):
        dlg = self._make_themed({"text_color": [10, 20, 30]})
        self.assertEqual((dlg._label_color.red(), dlg._label_color.green(), dlg._label_color.blue()), (10, 20, 30))


@requires_qt
class TestOnOkBehavior(unittest.TestCase):
    def test_empty_accepts_silently(self):
        from PyQt6.QtWidgets import QDialog
        dlg = _make()
        dlg._on_ok()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)


@requires_qt
class TestMomentDialogHeight(unittest.TestCase):
    """MomentDialog must open at a compact height (approx. 1/3 shorter than old default)."""

    # Before: sizeHint without the resize() call was 1009.
    _OLD_3X3_HEIGHT = 1009

    def _shown_height(self):
        dlg = _make()
        dlg.show()
        _APP.processEvents()
        return dlg.height()

    def test_3x3_height_at_least_25pct_shorter(self):
        h = self._shown_height()
        self.assertLess(
            h, self._OLD_3X3_HEIGHT * 0.75,
            f"3x3 dialog height {h} must be at least 25% shorter than old sizeHint "
            f"{self._OLD_3X3_HEIGHT}",
        )

    def test_3x3_height_above_sane_minimum(self):
        h = self._shown_height()
        self.assertGreater(h, 250, f"3x3 dialog height {h} must stay above 250px")


if __name__ == "__main__":
    unittest.main()

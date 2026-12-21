"""#109: each Log this moment answer box shows its configured number of full lines."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.views.test_moment_dialog import requires_qt


def _config(lines=None, floor=None):
    three = {}
    if lines is not None:
        three["edit_visible_lines"] = lines
    if floor is not None:
        three["edit_minimum_height"] = floor
    return {"ui": {"dialogs": {"moment": {"three_by_three": three}}}}


def _dialog(config):
    from app.views.dialogs.moment_dialog import MomentDialog
    return MomentDialog(config, 5, "Nf3", True, None)


def _expected(dlg, edit, lines):
    """Same terms the dialog uses: lines, document margin, vertical padding, border."""
    from app.views.dialogs.moment_dialog import MomentDialog
    return (
        lines * edit.fontMetrics().lineSpacing()
        + 2 * int(edit.document().documentMargin())
        + 2 * MomentDialog._TEXTEDIT_PADDING_VERTICAL
        + 2 * int(dlg._input_border_width)
    )


@requires_qt
class TestAnswerBoxHeight(unittest.TestCase):
    def test_default_is_two_lines_computed_from_font_metrics(self):
        dlg = _dialog(_config())
        for _, edit in dlg._threexthree_edits:
            expected = _expected(dlg, edit, 2)
            self.assertGreaterEqual(expected, 2 * edit.fontMetrics().lineSpacing())
            self.assertEqual(edit.minimumHeight(), max(dlg._three_by_three_edit_min_height, expected))
            self.assertGreaterEqual(edit.minimumHeight(), expected)
            self.assertGreater(edit.minimumHeight(), 2 * edit.fontMetrics().lineSpacing())

    def test_three_visible_lines_gives_a_taller_box(self):
        dlg2 = _dialog(_config(lines=2))
        two = dlg2._threexthree_edits[0][1].minimumHeight()
        dlg3 = _dialog(_config(lines=3))
        edit3 = dlg3._threexthree_edits[0][1]
        self.assertGreater(edit3.minimumHeight(), two)
        self.assertGreaterEqual(edit3.minimumHeight(), _expected(dlg3, edit3, 3))

    def test_configured_minimum_is_still_a_floor(self):
        dlg = _dialog(_config(lines=1, floor=500))
        for _, edit in dlg._threexthree_edits:
            self.assertEqual(edit.minimumHeight(), 500)

    def test_dialog_grows_with_taller_boxes(self):
        short = _dialog(_config(lines=2)).height()
        tall = _dialog(_config(lines=6)).height()
        self.assertGreater(tall, short)

    def test_dialog_height_comes_from_the_size_hint(self):
        dlg = _dialog(_config())
        self.assertEqual(dlg.height(), dlg.minimumSizeHint().height())


if __name__ == "__main__":
    unittest.main()

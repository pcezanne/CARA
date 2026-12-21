"""#110: MomentDialog tells OK-with-every-answer-blank apart from Cancel."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.views.test_moment_dialog import _make, requires_qt


@requires_qt
class TestBlankOkVersusCancel(unittest.TestCase):
    def test_get_entries_is_empty_when_every_box_is_blank(self):
        dlg = _make()
        for _, edit in dlg._threexthree_edits:
            edit.setPlainText("   \n ")  # whitespace only counts as blank
        self.assertEqual(dlg.get_entries(), [])

    def test_tag_moment_returns_none_on_reject(self):
        from PyQt6.QtWidgets import QDialog
        from app.views.dialogs.moment_dialog import MomentDialog
        with patch.object(MomentDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            self.assertIsNone(MomentDialog.tag_moment({}, 1, "e4", True, None))

    def test_tag_moment_returns_empty_list_on_accept_with_blanks(self):
        from PyQt6.QtWidgets import QDialog
        from app.views.dialogs.moment_dialog import MomentDialog
        existing = [{"preset": "3x3", "cat": "Why1", "why": "old"}]

        def accept_after_clearing(self_):
            for _, edit in self_._threexthree_edits:
                edit.clear()
            return QDialog.DialogCode.Accepted

        with patch.object(MomentDialog, "exec", new=accept_after_clearing):
            result = MomentDialog.tag_moment({}, 1, "e4", True, existing)
        self.assertEqual(result, [])
        self.assertIsNotNone(result)


if __name__ == "__main__":
    unittest.main()

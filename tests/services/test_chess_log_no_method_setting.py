"""Chess Log has one Method (3x3): there is no Method setting, and an old one is left alone."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from app.models.user_settings_model import UserSettingsModel
from app.services.user_settings_service import UserSettingsService
from app.utils.path_resolver import get_app_root


class TestNoMethodSetting(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.mkdtemp()
        self._path = Path(self._tmp_dir) / "user_settings.json"

    def tearDown(self):
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    def test_template_has_no_method_choice(self):
        template = json.loads((get_app_root() / "user_settings.json.template").read_text(encoding="utf-8"))
        self.assertNotIn("active_preset", template["chess_log"])
        self.assertNotIn("charts", template["chess_log"])

    def test_fresh_settings_have_no_method_choice(self):
        svc = UserSettingsService(settings_path=self._path)
        svc.load()
        svc.migrate()  # as at startup: fills missing sections from the template
        self.assertNotIn("active_preset", svc.get_chess_log())

    def test_old_saved_method_choice_is_neither_used_nor_removed(self):
        self._path.write_text(json.dumps({"chess_log": {"active_preset": "CLAMP"}}), encoding="utf-8")
        svc = UserSettingsService(settings_path=self._path)
        svc.load()
        svc.migrate()
        svc.save()
        saved = json.loads(self._path.read_text(encoding="utf-8"))
        self.assertEqual(saved["chess_log"]["active_preset"], "CLAMP")

    def test_model_fallback_for_malformed_section_is_empty(self):
        model = UserSettingsModel()
        model._settings["chess_log"] = "not a dict"
        self.assertEqual(model.get_chess_log(), {})

    def test_no_chess_log_settings_charts_api(self):
        model = UserSettingsModel()
        self.assertFalse(hasattr(model, "update_chess_log_charts_settings"))
        self.assertFalse(hasattr(model, "chess_log_charts_changed"))
        self.assertFalse(hasattr(UserSettingsService, "update_chess_log_charts_settings"))

class TestNoChartOrMethodLeftovers(unittest.TestCase):
    """#108: no chart, CLAMP/CCT or Method entries remain in config, themes or the loader lists."""

    _FILES = ("config.json", "style_default.config.json", "style_light.config.json",
              "style_scholar.config.json", "config_loader.py")
    _BANNED = ("chess_log_charts", "chess_log_settings", "narrative_glossaries",
               "narrative_method_notes", "tooltip_clamp_cct", "category_colors", "chess_log.classifier\"")

    def _text(self, name):
        from pathlib import Path
        return (Path(__file__).resolve().parents[2] / "app" / "config" / name).read_text(encoding="utf-8")

    def test_no_banned_keys_in_config_files(self):
        for name in self._FILES:
            text = self._text(name)
            for banned in self._BANNED:
                self.assertNotIn(banned, text, f"{banned!r} still in {name}")

    def test_chess_log_tab_block_exists_in_every_theme_and_config(self):
        import json
        for name in self._FILES[:4]:
            detail = json.loads(self._text(name)).get("ui", {}).get("panels", {}).get("detail", {})
            self.assertIn("chess_log_tab", detail, name)
            self.assertNotIn("chess_log_charts", detail, name)

    def test_no_chart_named_chess_log_files(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        found = [str(p.relative_to(root)) for p in (root / "app").rglob("*chess_log*chart*")
                 if "__pycache__" not in p.parts]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()

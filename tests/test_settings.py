import json
import tempfile
import unittest
from pathlib import Path

from revoscan_launcher import settings
from revoscan_launcher.gpu import DEFAULT_TARGET_KEY


class SettingsTests(unittest.TestCase):
    def test_defaults_when_nothing_was_saved(self):
        with tempfile.TemporaryDirectory() as temp:
            loaded = settings.load(Path(temp) / "settings.json")
        self.assertEqual(loaded, settings.Settings())
        self.assertFalse(loaded.usb_enabled)
        self.assertFalse(loaded.mapping_enabled)  # spoofing is never on by default
        self.assertEqual(loaded.target_key, DEFAULT_TARGET_KEY)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "nested/settings.json"
            saved = settings.Settings(usb_enabled=True, mapping_enabled=True, target_key="rx-7700-xt")
            settings.save(path, saved)
            self.assertEqual(settings.load(path), saved)
            self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_corrupt_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(settings.load(path), settings.Settings())
            path.write_text('["a list"]', encoding="utf-8")
            self.assertEqual(settings.load(path), settings.Settings())

    def test_unknown_target_and_wrong_types_are_not_trusted(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            path.write_text(
                json.dumps({"usb_enabled": "yes", "mapping_enabled": 1, "target_key": "intel-b580", "extra": 5}),
                encoding="utf-8",
            )
            loaded = settings.load(path)
        self.assertFalse(loaded.usb_enabled)
        self.assertFalse(loaded.mapping_enabled)
        self.assertEqual(loaded.target_key, DEFAULT_TARGET_KEY)

    def test_display_scale_is_off_by_default_and_round_trips(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            self.assertEqual(settings.load(path).display_scale, 0)  # 0 = leave Wine alone
            settings.save(path, settings.Settings(display_scale=200))
            self.assertEqual(settings.load(path).display_scale, 200)

    def test_unsupported_display_scale_is_not_trusted(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            for bad in (137, "200", True, -100, 2.0, None):
                path.write_text(json.dumps({"display_scale": bad}), encoding="utf-8")
                self.assertEqual(settings.load(path).display_scale, 0, bad)

    def test_default_path_follows_xdg_config_home(self):
        self.assertEqual(
            settings.default_path({"XDG_CONFIG_HOME": "/cfg"}),
            Path("/cfg/revoscan-linux-launcher/settings.json"),
        )
        self.assertEqual(
            settings.default_path({"HOME": "/home/u"}),
            Path("/home/u/.config/revoscan-linux-launcher/settings.json"),
        )

    def test_unwritable_location_does_not_raise(self):
        self.assertFalse(settings.save(Path("/proc/nope/settings.json"), settings.Settings()))


if __name__ == "__main__":
    unittest.main()

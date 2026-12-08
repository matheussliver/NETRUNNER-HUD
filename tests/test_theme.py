"""TEMA: the HUD's look, chosen on any screen and saved on the laptop."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import hud_theme


class ThemeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "netrunner-hud" / "theme.json"

    def test_defaults_to_cyberpunk_without_a_file(self):
        self.assertEqual(hud_theme.current(self.path), "cyberpunk")

    def test_saves_and_reads_back(self):
        result = hud_theme.choose({"theme": "gameboy"}, self.path)

        self.assertEqual(result, {"theme": "gameboy"})
        self.assertEqual(hud_theme.current(self.path), "gameboy")
        self.assertEqual(json.loads(self.path.read_text()), {"theme": "gameboy"})

    def test_unknown_themes_are_refused_and_change_nothing(self):
        hud_theme.choose({"theme": "snes"}, self.path)
        for body in (None, [], {}, {"theme": "../../etc"}, {"theme": 3}, {"theme": "CYBERPUNK"}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                hud_theme.choose(body, self.path)

        self.assertEqual(hud_theme.current(self.path), "snes")

    def test_broken_or_unknown_file_falls_back(self):
        self.path.parent.mkdir(parents=True)
        for raw in ("{not json", '["gameboy"]', '{"theme": "vaporwave"}'):
            with self.subTest(raw=raw):
                self.path.write_text(raw)
                self.assertEqual(hud_theme.current(self.path), "cyberpunk")

    def test_every_theme_is_listed_once(self):
        self.assertEqual(hud_theme.THEMES, ("cyberpunk", "gameboy", "snes"))


if __name__ == "__main__":
    unittest.main()

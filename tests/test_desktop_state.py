import json
import tempfile
import unittest
from pathlib import Path

import nexus_desktop as d


class WindowStateTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "window-state.json").write_text(text)
            return d.load_window_state(tmp, [(0, 0, 1920, 1080)])

    def test_hostile_or_corrupt_state_files_fall_back_to_defaults(self):
        for text in ('{"width": Infinity, "height": 700}', '{"width": 1e999, "height": 700}',
                     '[1,2]', 'not json', '{"width": "x"}', '{"width": null, "height": null}',
                     '{"width": 50, "height": 50}'):
            state = self.load(text)
            self.assertEqual((state["width"], state["height"]), d.DEFAULT_SIZE, text)

    def test_valid_state_restored_and_offscreen_position_dropped(self):
        ok = self.load('{"width": 1200, "height": 800, "x": 100, "y": 80, "maximized": true}')
        self.assertEqual((ok["width"], ok["x"], ok["maximized"]), (1200, 100, True))
        off = self.load('{"width": 1200, "height": 800, "x": 99999, "y": 80}')
        self.assertIsNone(off["x"])


if __name__ == "__main__":
    unittest.main()

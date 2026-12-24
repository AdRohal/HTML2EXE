"""The window of the builder: maximizing keeps the taskbar free, and only the title bar moves it."""
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from h2e import window  # noqa: E402


class WindowTests(unittest.TestCase):
    def test_a_maximized_window_keeps_the_taskbar_free(self):
        screen = (0, 0, 1920, 1200)
        self.assertEqual(window.usable_area(screen, (48, 0, 1920, 1200)), (48, 0, 1920, 1200))
        self.assertEqual(window.usable_area(screen, (0, 0, 1920, 1152)), (0, 0, 1920, 1152))

    def test_a_taskbar_that_hides_itself_can_still_be_called_up(self):
        screen = (0, -1080, 1920, 0)
        self.assertEqual(window.usable_area(screen, screen, [3]), (0, -1080, 1920, -2))
        self.assertEqual(window.usable_area(screen, screen, [0]), (2, -1080, 1920, 0))

    def test_only_known_parts_can_be_dragged(self):
        controls = window.Controls(mock.MagicMock())
        with self.assertRaises(ValueError):
            controls.drag('page')
        controls.drag('title')                                   # no native frame: nothing happens, no error

    def test_the_page_itself_never_moves_the_window(self):
        with open(os.path.join(ROOT, 'builder.py'), encoding='utf-8') as fh:
            self.assertIn('easy_drag=False', fh.read())
        with open(os.path.join(ROOT, 'builder_ui', 'index.html'), encoding='utf-8') as fh:
            self.assertNotIn('pywebview-drag-region', fh.read())
        with open(os.path.join(ROOT, 'builder_ui', 'app.js'), encoding='utf-8') as fh:
            used = set(re.search(r"for \(const part of \[(.*?)\]", fh.read()).group(1).replace("'", '').split(', ')) | {'title'}
        self.assertEqual(used, set(window.PARTS))


if __name__ == '__main__':
    unittest.main()

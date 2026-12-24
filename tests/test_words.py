"""The languages of a finished app: every text is there, and the language of the person is found."""
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from h2e import launcher, words  # noqa: E402


class WordsTests(unittest.TestCase):
    def test_every_language_has_every_text(self):
        english = words.LANGUAGES['en'].WORDS
        fields = {k: sorted(re.findall(r'\{\w+\}', v)) for k, v in english.items()}
        for code, module in words.LANGUAGES.items():
            self.assertEqual({k: sorted(re.findall(r'\{\w+\}', v)) for k, v in module.WORDS.items()}, fields, code)
        self.assertEqual(set(words.WINDOWS.values()), set(words.LANGUAGES))

    def test_the_language_of_the_person(self):
        root = tempfile.mkdtemp()
        scope = {'__name__': 'launcher', '__file__': os.path.join(root, 'main.py')}
        exec(launcher.render_launcher({'mode': 'dotnet', 'app_id': 'H2E-x', 'title': 'Shop'}), scope)
        scope['app_data_dir'] = lambda: root
        kernel = mock.Mock()
        with mock.patch('ctypes.windll', mock.Mock(kernel32=kernel), create=True):
            for number, code in ((0x040c, 'fr'), (0x1801, 'ar'), (0x0416, 'pt'), (0x0804, 'zh'), (0x0407, 'en')):
                kernel.GetUserDefaultUILanguage.return_value, scope['LANGUAGE'][0] = number, ''
                self.assertEqual(scope['language'](), code)
            api = scope['SetupApi']()
            api.language('ja')                                   # a page of the site cannot change it
            self.assertEqual(scope['language'](), 'en')
            api._open = True
            api.language('../x')
            api.language('ar')
            scope['LANGUAGE'][0] = ''
            self.assertEqual(scope['language'](), 'ar')
        self.assertIn('\u2068Shop\u2069', scope['say']('setup_title', app='Shop'))
        self.assertIn('lang="ar"', scope['wait_page']())


if __name__ == '__main__':
    unittest.main()

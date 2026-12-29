import re
import unittest

import gramps_db
import language


class LanguageTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(language.set_language, language.gLanguage)

    def test_translate_uses_the_book_language_unless_told_otherwise(self):
        language.set_language('en')
        self.assertEqual(language.translate('birth'), 'birth')
        self.assertEqual(language.translate('birth', 'nl'), 'geboorte')
        language.set_language('nl')
        self.assertEqual(language.translate('birth'), 'geboorte')

    def test_capital_and_spaces(self):
        self.assertEqual(language.translate('Birth', 'nl'), 'Geboorte')
        self.assertEqual(language.translate('birth ', 'nl'), 'geboorte')

    def test_unknown_string_is_empty_with_a_warning(self):
        with self.assertLogs(level='WARNING'):
            self.assertEqual(language.translate('no such key'), '')
        self.assertFalse(language.has_translation('no such key'))
        self.assertEqual(language.translate(''), '')

    def test_every_string_is_complete(self):
        for v_key, v_translations in language.gStrings.items():
            with self.subTest(v_key):
                self.assertTrue(v_translations.get('en'))
                self.assertTrue(v_translations.get('nl'))
                # The same {0}, {1} must be filled in whatever the language
                self.assertEqual(set(re.findall(r'\{\d\}', v_translations['en'])),
                                 set(re.findall(r'\{\d\}', v_translations['nl'])))

    def test_every_event_type_is_translated(self):
        for v_name in gramps_db.c_event_type_dict.values():
            with self.subTest(v_name):
                self.assertTrue(language.has_translation(v_name))


if __name__ == '__main__':
    unittest.main()

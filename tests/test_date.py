import datetime
import unittest

import date
import gramps_db
import language

from tests.fake_gramps import make_date


class DateTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(language.set_language, language.gLanguage)
        language.set_language('en')

    def test_no_date(self):
        for v_date in (date.Date(None), date.Date(make_date())):
            self.assertIsNone(v_date.get_start_date())
            self.assertIsNone(v_date.get_end_date())
            self.assertIsNone(v_date.get_mid_date())
            self.assertEqual(v_date.__date_to_text__(), '-')
            self.assertEqual(v_date.get_start_date_text(), '-')

    def test_unknown_day_and_month_become_the_first(self):
        self.assertEqual(date.Date(make_date(0, 0, 1850)).get_start_date(), datetime.date(1850, 1, 1))
        self.assertEqual(date.Date(make_date(0, 6, 1850)).get_start_date(), datetime.date(1850, 6, 1))

    def test_full_date_as_text(self):
        v_date = date.Date(make_date(14, 3, 1850))
        self.assertEqual(v_date.__date_to_text__(), '14 Mar 1850')
        self.assertEqual(v_date.__date_to_text__(False), '14 March 1850')
        self.assertEqual(v_date.get_start_date_text(False), '14 March 1850')

    def test_text_follows_the_book_language(self):
        language.set_language('nl')
        self.assertEqual(date.Date(make_date(14, 3, 1850)).__date_to_text__(), '14 mrt 1850')

    def test_modifiers(self):
        for v_modifier, v_word in ((gramps_db.c_date_modifier_before, 'Before'),
                                   (gramps_db.c_date_modifier_after, 'After'),
                                   (gramps_db.c_date_modifier_about, 'About')):
            with self.subTest(v_word):
                v_date = date.Date(make_date(14, 3, 1850, p_modifier=v_modifier))
                self.assertEqual(v_date.__date_to_text__(False), v_word + ' 14 March 1850')

    def test_range_and_span(self):
        v_range = date.Date(make_date(1, 3, 1850, (5, 3, 1850), gramps_db.c_date_modifier_range))
        self.assertEqual(v_range.__date_to_text__(False), 'between 1 March 1850 and 5 March 1850')
        self.assertEqual(v_range.get_end_date(), datetime.date(1850, 3, 5))
        self.assertEqual(v_range.get_mid_date(), datetime.date(1850, 3, 3))

        v_span = date.Date(make_date(1, 3, 1850, (5, 3, 1850), gramps_db.c_date_modifier_span))
        self.assertEqual(v_span.__date_to_text__(False), 'from 1 March 1850 until 5 March 1850')

    @unittest.expectedFailure
    def test_unknown_parts_are_left_out_of_the_text(self):
        # Known bug: a date known only to the year is printed as "1 January 1850", because
        # Date fills in the missing day and month before the text is made.
        self.assertEqual(date.Date(make_date(0, 0, 1850)).__date_to_text__(False), '1850')


if __name__ == '__main__':
    unittest.main()

import csv
import datetime
import pathlib
import tempfile
import unittest

import date
import gramps_db
import language

from chart import cohort
from chart import extract
from chart import geo
from chart import gramps_cache
from tests.fake_gramps import FakeGramps, make_date, make_family


class CohortTest(unittest.TestCase):
    def setUp(self):
        self.gramps = make_family()
        self.addCleanup(self.gramps.close)

    def make_cohort(self, p_start='I9001', **p_options):
        return cohort.Cohort(p_start, gramps_cache.GrampsCache(self.gramps.cursor), **p_options)

    def test_ancestors_and_siblings(self):
        v_cohort = self.make_cohort()
        self.assertEqual(v_cohort.get_generation_counts(), {1: 2, 2: 3, 3: 1})
        self.assertEqual(v_cohort.get_member('I9001').__relation__, cohort.c_relation_start)
        self.assertEqual(v_cohort.get_member('I9002').__relation__, cohort.c_relation_sibling)
        self.assertEqual(v_cohort.get_member('I9005').__path__, 'MM')
        self.assertEqual(v_cohort.get_member('I9005').__branch__, 'paternal')
        self.assertEqual(v_cohort.get_member('I9004').__branch__, 'maternal')
        self.assertEqual(v_cohort.get_member('I9007').__branch__, 'paternal')

    def test_private_person_is_left_out(self):
        v_cohort = self.make_cohort()
        self.assertIsNone(v_cohort.get_member('I9006'))
        self.assertEqual(v_cohort.get_suppressed_count(), 1)

    def test_ancestors_of_a_private_person_are_kept(self):
        self.gramps.add_person('I9020', p_parents=['F9020'])
        self.gramps.add_person('I9021', p_parents=['F9021'], p_families=['F9020'], p_private=True)
        self.gramps.add_person('I9022', p_families=['F9021'])
        self.gramps.add_family('F9020', 'I9021', None, ['I9020'])
        self.gramps.add_family('F9021', 'I9022', None, ['I9021'])
        self.assertEqual(set(self.make_cohort('I9020').get_handles()), {'I9020', 'I9022'})

    def test_scope_and_generation_limit(self):
        self.assertEqual(set(self.make_cohort(p_scope=cohort.c_scope_ancestors).get_handles()),
                         {'I9001', 'I9003', 'I9004', 'I9005'})
        self.assertEqual(set(self.make_cohort(p_max_generations=1).get_handles()), {'I9001', 'I9002'})

        self.gramps.add_person('I9030')
        v_cohort = self.make_cohort(p_scope=cohort.c_scope_all)
        self.assertEqual(v_cohort.get_member('I9030').__relation__, cohort.c_relation_other)

    def test_circular_parents_end(self):
        self.gramps.add_person('I9040', p_parents=['F9040'], p_families=['F9041'])
        self.gramps.add_person('I9041', p_parents=['F9041'], p_families=['F9040'])
        self.gramps.add_family('F9040', 'I9041', None, ['I9040'])
        self.gramps.add_family('F9041', 'I9040', None, ['I9041'])
        self.assertEqual(set(self.make_cohort('I9040').get_handles()), {'I9040', 'I9041'})

    def test_start_person_lookup(self):
        self.assertEqual(cohort.get_start_person_handle('I9001', self.gramps.cursor), 'I9001')
        self.assertIsNone(cohort.get_start_person_handle('I0000', self.gramps.cursor))


class FactTableTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(language.set_language, language.gLanguage)
        language.set_language('nl')
        self.gramps = make_family()
        self.addCleanup(self.gramps.close)

    def make_table(self, p_start='I9001'):
        v_cache = gramps_cache.GrampsCache(self.gramps.cursor)
        return extract.FactTable(cohort.Cohort(p_start, v_cache), v_cache, geo.PlaceIndex(self.gramps.cursor))

    def test_rows(self):
        v_table = self.make_table()
        # The marriage counts for both partners
        self.assertEqual([(v_row['event_gramps_id'], v_row['person_gramps_id']) for v_row in v_table.get_rows()],
                         [('E9005', 'I9003'), ('E9003', 'I9003'), ('E9003', 'I9004'),
                          ('E9001', 'I9001'), ('E9004', 'I9001'), ('E9002', 'I9001')])
        self.assertEqual(v_table.get_year_range(), (1870, 1970))

        v_birth = v_table.get_rows()[3]
        self.assertEqual(v_birth['label'], 'Geboorte Jan Voorbeeld')
        self.assertEqual(v_birth['event_category'], extract.c_category_vital)
        self.assertEqual(v_birth['date_start'], datetime.date(1900, 3, 2))
        self.assertEqual((v_birth['latitude'], v_birth['longitude']), (51.5, 5.0))
        self.assertTrue(v_birth['coord_inherited'])

    def test_private_event_and_place(self):
        self.gramps.add_place('P9020', 'Geheim', gramps_db.c_place_type_village, p_private=True)
        self.gramps.add_event('E9020', gramps_db.c_event_birth, make_date(1, 1, 1900), p_private=True)
        self.gramps.add_event('E9021', gramps_db.c_event_death, make_date(1, 1, 1950), 'P9020')
        self.gramps.add_person('I9050', p_events=['E9020', 'E9021'])
        v_table = self.make_table('I9050')

        v_row, = v_table.get_rows()
        self.assertEqual(v_row['event_gramps_id'], 'E9021')
        self.assertEqual((v_row['place_name'], v_row['latitude']), ('', None))
        self.assertEqual(v_table.get_suppressed_counts(), {'events': 1, 'places': 1})
        self.assertEqual(v_table.get_placed_rows(), [])

    def test_event_without_date_or_place_is_dropped(self):
        self.gramps.add_event('E9022', gramps_db.c_event_birth)
        self.gramps.add_person('I9051', p_events=['E9022'])
        v_table = self.make_table('I9051')
        self.assertEqual(len(v_table), 0)
        self.assertEqual(v_table.get_year_range(), (None, None))

    def test_mistyped_year_does_not_stretch_the_range(self):
        self.gramps.add_event('E9023', gramps_db.c_event_birth, make_date(1, 1, 190))
        self.gramps.add_event('E9024', gramps_db.c_event_death, make_date(1, 1, 1950))
        self.gramps.add_person('I9052', p_events=['E9023', 'E9024'])
        v_table = self.make_table('I9052')
        self.assertEqual(v_table.get_year_range(), (1950, 1950))
        self.assertEqual(len(v_table.get_suspect_rows()), 1)

    def test_csv(self):
        with tempfile.TemporaryDirectory() as v_folder:
            v_path = pathlib.Path(v_folder, 'facts.csv')
            self.make_table().write_csv(str(v_path))
            with open(v_path, newline='', encoding='utf-8') as v_file:
                v_rows = list(csv.DictReader(v_file, delimiter=';'))
        self.assertEqual(len(v_rows), 6)
        self.assertEqual((v_rows[0]['date_start'], v_rows[0]['date_end']), ('1870-02-01', ''))


class DateChecksTest(unittest.TestCase):
    def test_precision(self):
        for v_date, v_precision in ((make_date(1, 2, 1900), extract.c_precision_day),
                                    (make_date(0, 2, 1900), extract.c_precision_month),
                                    (make_date(0, 0, 1900), extract.c_precision_year),
                                    (make_date(), extract.c_precision_none),
                                    (None, extract.c_precision_none)):
            with self.subTest(v_precision):
                self.assertEqual(extract.get_date_precision(date.Date(v_date)), v_precision)
        self.assertEqual(extract.get_date_precision(None), extract.c_precision_none)

    def test_problems(self):
        def get_problems(p_start, p_end=None):
            return extract.get_date_problems({'date_start': p_start, 'date_end': p_end})

        self.assertEqual(get_problems(None), [])
        self.assertEqual(get_problems(datetime.date(1900, 1, 1), datetime.date(1901, 1, 1)), [])
        self.assertIn('before 1400', get_problems(datetime.date(190, 1, 1))[0])
        self.assertIn('in the future', get_problems(datetime.date(9000, 1, 1))[0])
        self.assertIn('precedes', get_problems(datetime.date(1901, 1, 1), datetime.date(1900, 1, 1))[0])


if __name__ == '__main__':
    unittest.main()

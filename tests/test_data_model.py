import datetime
import unittest

import family
import gramps_db
import language
import person
import place

from tests.fake_gramps import make_family


class DataModelTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(language.set_language, language.gLanguage)
        language.set_language('en')
        self.gramps = make_family()
        self.addCleanup(self.gramps.close)

    def get_person(self, p_handle):
        return person.Person(p_handle, self.gramps.cursor)

    def get_place(self, p_handle):
        return place.Place(p_handle, self.gramps.cursor)

    def test_person_fields(self):
        v_person = self.get_person('I9001')
        self.assertEqual((v_person.__given_names__, v_person.__surname__, v_person.__call_name__),
                         ('Jan Test', 'Voorbeeld', 'Jan'))
        self.assertEqual(v_person.get_gramps_id(), 'I9001')
        self.assertEqual(v_person.__gender__, gramps_db.c_gender_male)

    def test_unknown_person_is_empty(self):
        self.assertIsNone(self.get_person('I0000').__handle__)

    def test_birth_and_death_dates(self):
        v_person = self.get_person('I9001')
        self.assertEqual(v_person.get_birth_date(), datetime.date(1900, 3, 2))
        self.assertEqual(v_person.get_death_date(), datetime.date(1970, 5, 4))
        self.assertIsNone(self.get_person('I9002').get_birth_date())
        self.assertIsNone(self.get_person('I9002').get_death_date())

    def test_relatives(self):
        v_person = self.get_person('I9001')
        self.assertEqual(v_person.get_father_handle(), 'I9003')
        self.assertEqual(v_person.get_mother_handle(), 'I9004')
        self.assertEqual(v_person.get_sibling_handles(), ['I9002'])
        self.assertEqual(self.get_person('I9003').get_partner_handles(), ['I9004'])
        self.assertEqual(self.get_person('I9004').get_partner_handles(), ['I9003'])
        self.assertEqual(self.get_person('I9003').get_child_handles(), ['I9001', 'I9002'])

    def test_person_without_parents(self):
        v_person = self.get_person('I9004')
        self.assertIsNone(v_person.get_father_handle())
        self.assertIsNone(v_person.get_mother_handle())
        self.assertEqual(v_person.get_sibling_handles(), [])

    def test_events_can_be_filtered(self):
        v_person = self.get_person('I9001')

        def get_handles(**p_filter):
            return [v_event.__handle__ for v_event in v_person.get_events(**p_filter)]

        self.assertEqual(get_handles(), ['E9004', 'E9001', 'E9002'])
        self.assertEqual(get_handles(p_type=gramps_db.c_event_birth), ['E9001'])
        self.assertEqual(get_handles(p_type={gramps_db.c_event_birth, gramps_db.c_event_death}), ['E9001', 'E9002'])
        self.assertEqual(get_handles(p_role=gramps_db.c_role_witness), [])

    def test_missing_descriptions_are_generated(self):
        v_occupation, v_birth, _ = self.get_person('I9001').get_events()
        self.assertEqual(v_occupation.get_description(), 'Bakker')
        self.assertFalse(v_occupation.__description_generated__)
        self.assertTrue(v_birth.__description_generated__)
        self.assertTrue(v_birth.get_description().startswith('Birth Jan Test Voorbeeld [Voorbeeldstraat, 2 '))

    def test_family_event_names_both_partners(self):
        v_event, = family.Family('F9001', self.gramps.cursor).get_events()
        self.assertIn('Piet Voorbeeld & Maria Proefman', v_event.get_description())

    def test_family_event_with_an_unknown_partner(self):
        self.gramps.add_family('F9003', p_mother='I9004', p_events=['E9003'])
        v_event, = family.Family('F9003', self.gramps.cursor).get_events()
        self.assertIn('Marriage Maria Proefman [', v_event.get_description())

    def test_source_status_shows_which_events_have_a_scan(self):
        self.assertEqual(self.get_person('I9001').get_source_status(), {'b': 'b', 'm': '', 'd': ''})
        self.assertEqual(self.get_person('I9003').get_source_status(), {'b': '', 'm': 'm', 'd': ''})

    def test_place_as_text(self):
        v_street = self.get_place('P9004')
        self.assertEqual(v_street.__place_to_text__(), 'Voorbeeldstraat')
        self.assertEqual(v_street.__place_to_text__(True),
                         'Voorbeeldstraat, Voorbeelddorp, Voorbeeldprovincie, Nederland')
        self.assertEqual(v_street.__street_to_text__(), 'Voorbeeldstraat')
        self.assertEqual(v_street.__city_to_text__(), 'Voorbeelddorp')
        self.assertEqual(v_street.__country_to_text__(), 'Nederland')
        self.assertEqual(self.get_place('P9003').__street_to_text__(), '')

    def test_nearest_place_of_a_type(self):
        v_street = self.get_place('P9004')
        self.assertEqual(v_street.get_street().__handle__, 'P9004')
        self.assertEqual(v_street.get_city().__handle__, 'P9003')
        self.assertEqual(v_street.get_country().__handle__, 'P9001')

    def test_place_can_be_its_own_city_or_country(self):
        self.assertEqual(self.get_place('P9003').get_city().__handle__, 'P9003')
        self.assertEqual(self.get_place('P9001').get_country().__handle__, 'P9001')

    def test_no_place_of_the_wanted_type(self):
        self.assertIsNone(self.get_place('P9002').get_city())
        self.assertIsNone(self.get_place('P9003').get_street())


if __name__ == '__main__':
    unittest.main()

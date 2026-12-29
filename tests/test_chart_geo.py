import pathlib
import tempfile
import unittest

import gramps_db

from chart import geo
from tests.fake_gramps import FakeGramps, add_places


class CoordinateTextTest(unittest.TestCase):
    def test_decimal_degrees(self):
        self.assertEqual(geo.parse_coordinate('51.5'), 51.5)
        self.assertEqual(geo.parse_coordinate(' 51,5 '), 51.5)
        self.assertEqual(geo.parse_coordinate('-0.25'), -0.25)
        self.assertEqual(geo.parse_coordinate(5), 5.0)

    def test_degrees_minutes_seconds(self):
        self.assertAlmostEqual(geo.parse_coordinate('52°5\'30"N'), 52.0916667)
        self.assertAlmostEqual(geo.parse_coordinate('N 52 05 30'), 52.0916667)
        self.assertAlmostEqual(geo.parse_coordinate("10°30'W"), -10.5)
        self.assertAlmostEqual(geo.parse_coordinate("10°30'S"), -10.5)

    def test_missing_or_unreadable(self):
        self.assertIsNone(geo.parse_coordinate(None))
        self.assertIsNone(geo.parse_coordinate('  '))
        with self.assertLogs(level='WARNING'):
            self.assertIsNone(geo.parse_coordinate('unknown'))

    def test_distance(self):
        self.assertEqual(geo.haversine_km(52.0, 5.0, 52.0, 5.0), 0.0)
        # One degree of latitude is about 111 km everywhere, one of longitude shrinks with latitude
        self.assertAlmostEqual(geo.haversine_km(0.0, 0.0, 1.0, 0.0), 111.19, places=1)
        self.assertAlmostEqual(geo.haversine_km(60.0, 0.0, 60.0, 1.0), 55.6, places=1)


class PlaceIndexTest(unittest.TestCase):
    def setUp(self):
        self.gramps = FakeGramps()
        self.addCleanup(self.gramps.close)
        add_places(self.gramps)

    def make_index(self, p_worksheet=None):
        v_index = geo.PlaceIndex(self.gramps.cursor)
        if p_worksheet is not None:
            with tempfile.TemporaryDirectory() as v_folder:
                v_path = pathlib.Path(v_folder, 'geocache.csv')
                v_path.write_text(p_worksheet, encoding='utf-8')
                v_index.read_geocache(str(v_path))
        return v_index

    def test_names_and_types(self):
        v_index = self.make_index()
        self.assertEqual(v_index.get_label('P9004'), 'Voorbeeldstraat, Voorbeelddorp, Voorbeeldprovincie, Nederland')
        self.assertEqual(v_index.get_country_name('P9004'), 'Nederland')
        self.assertEqual(v_index.get_country_name('P9001'), '')
        self.assertEqual(v_index.get_type_name('P0000'), 'Unknown')

    def test_custom_type_name_wins(self):
        self.gramps.add_place('P9010', 'Voorbeeldhof', gramps_db.c_place_type_custom, p_type_name='Cemetery')
        self.assertEqual(self.make_index().get_type_name('P9010'), 'Cemetery')

    def test_circular_hierarchy_ends(self):
        self.gramps.add_place('P9011', 'A', gramps_db.c_place_type_village, 'P9012')
        self.gramps.add_place('P9012', 'B', gramps_db.c_place_type_village, 'P9011')
        self.assertEqual(self.make_index().get_chain('P9011'), ['P9011', 'P9012'])

    def test_own_coordinate(self):
        v_coordinate = self.make_index().resolve('P9003')
        self.assertEqual((v_coordinate.__latitude__, v_coordinate.__longitude__), (51.5, 5.0))
        self.assertEqual(v_coordinate.__provenance__, geo.c_provenance_gramps)
        self.assertFalse(v_coordinate.__inherited__)
        self.assertFalse(v_coordinate.is_coarse())

    def test_coordinate_inherited_from_the_nearest_enclosing_place(self):
        v_coordinate = self.make_index().resolve('P9004')
        self.assertEqual(v_coordinate.__source_handle__, 'P9003')
        self.assertEqual(v_coordinate.__provenance__, geo.c_provenance_inherited)
        self.assertTrue(v_coordinate.is_verified())

    def test_country_coordinate_is_coarse(self):
        v_coordinate = self.make_index().resolve('P9005')
        self.assertEqual(v_coordinate.__source_handle__, 'P9001')
        self.assertTrue(v_coordinate.is_coarse())
        self.assertEqual(v_coordinate.get_radius_km(), 300.0)

    def test_nothing_to_resolve(self):
        self.gramps.add_place('P9013', 'Nergens', gramps_db.c_place_type_village)
        v_index = self.make_index()
        self.assertIsNone(v_index.resolve('P9013'))
        self.assertEqual(v_index.get_unresolved_handles(), ['P9013'])

    def test_private_enclosing_place_hides_what_is_inside(self):
        self.gramps.add_place('P9014', 'Geheim', gramps_db.c_place_type_village, p_private=True)
        self.gramps.add_place('P9015', 'Straat', gramps_db.c_place_type_street, 'P9014')
        v_index = self.make_index()
        self.assertTrue(v_index.is_private('P9015'))
        self.assertFalse(v_index.is_private('P9004'))

    def test_worksheet_coordinates(self):
        v_index = self.make_index('# a comment\n'
                                  'gramps_id;latitude;longitude;checked\n'
                                  'P9005;51.6;5.1;\n'
                                  'P9002;51.7;5.2;JV\n'
                                  'P9004;;;\n')
        self.assertEqual(v_index.resolve('P9005').__provenance__, geo.c_provenance_auto)
        self.assertFalse(v_index.resolve('P9005').is_verified())
        self.assertEqual(v_index.resolve('P9002').__provenance__, geo.c_provenance_verified)
        # A row without coordinates must not hide the one inherited from the village
        self.assertEqual(v_index.resolve('P9004').__source_handle__, 'P9003')
        self.assertEqual(v_index.resolve('P9005', p_use_geocache=False).__source_handle__, 'P9001')

        self.assertEqual(v_index.drop_unverified_geocache(), 1)
        self.assertEqual(v_index.resolve('P9005').__source_handle__, 'P9002')

    def test_comments_survive_a_spreadsheet(self):
        self.assertTrue(geo.is_comment_line('# comment'))
        self.assertTrue(geo.is_comment_line('"# Put a date in the ""checked"" column";;;'))
        self.assertTrue(geo.is_comment_line('\ufeff# comment'))
        self.assertFalse(geo.is_comment_line('P9001;51.5;5.0'))


if __name__ == '__main__':
    unittest.main()

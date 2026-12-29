import pathlib
import tempfile
import types
import unittest

import gramps_db

from chart import geo
from chart import geocoder
from chart import report
from tests.fake_gramps import make_family


class WorksheetTest(unittest.TestCase):
    """The coordinate worksheet holds hours of checking by hand, so rewriting it must never lose any."""

    def setUp(self):
        self.gramps = make_family()
        self.addCleanup(self.gramps.close)
        self.gramps.add_place('P9030', 'Nergens', gramps_db.c_place_type_village)
        self.gramps.add_event('E9030', gramps_db.c_event_residence, p_place='P9030')

        v_folder = tempfile.TemporaryDirectory()
        self.addCleanup(v_folder.cleanup)
        self.path = str(pathlib.Path(v_folder.name, 'geocache.csv'))

    def write(self, p_latitude='51.0'):
        """Writes the worksheet with a geocoder that finds everything at the given latitude."""

        v_hit = {'lat': p_latitude, 'lon': '5.0', 'importance': 0.5}
        v_index = geo.PlaceIndex(self.gramps.cursor)
        v_search = types.SimpleNamespace(search=lambda p_query: [v_hit])
        v_report = report.CoverageReport(self.gramps.cursor, v_index, None, None)
        return v_report.write_geocache(self.path, geocoder.PlaceGeocoder(v_search, v_index))

    def read_row(self):
        v_row, = geo.read_delimited_rows(self.path)
        return v_row

    def edit_row(self, **p_changes):
        v_row = self.read_row() | p_changes
        report.CoverageReport.__write_rows__(self.path, [v_row])

    def test_gap_is_filled_and_marked_as_unchecked(self):
        self.assertEqual(self.write()['geocoded'], 1)
        v_row = self.read_row()
        self.assertEqual((v_row['gramps_id'], v_row['latitude'], v_row['source'], v_row['checked']),
                         ('P9030', '51.000000', 'nominatim-auto', ''))

    def test_automatic_row_is_refreshed(self):
        self.write()
        self.assertEqual(self.write()['kept'], 0)

    def test_checked_row_is_kept(self):
        self.write()
        self.edit_row(checked='JV', notes='seen on the map')
        # Also when the geocoder agrees with it, which would otherwise look like an automatic row
        for v_latitude in ('51.0', '40.0'):
            with self.subTest(v_latitude):
                self.assertEqual(self.write(v_latitude)['kept'], 1)
                self.assertEqual((self.read_row()['latitude'], self.read_row()['notes']),
                                 ('51.000000', 'seen on the map'))

    def test_corrected_row_is_kept_even_if_not_marked(self):
        self.write()
        self.edit_row(latitude='51.2')
        self.assertEqual(self.write()['kept'], 1)
        self.assertEqual(self.read_row()['latitude'], '51.2')


if __name__ == '__main__':
    unittest.main()

import json
import pathlib
import tempfile
import unittest

from unittest import mock

import gramps_db

from chart import geo
from chart import geocoder
from tests.fake_gramps import FakeGramps, add_places


def make_hit(p_latitude=51.5, p_longitude=5.0, p_country='Nederland', p_importance=0.5, p_name='hit') -> dict:
    return {'lat': str(p_latitude), 'lon': str(p_longitude), 'importance': p_importance, 'display_name': p_name,
            'category': 'place', 'type': 'village', 'address': {'country': p_country}}


class FakeSearch:
    """Stands in for NominatimGeocoder, so no test uses the network."""

    def __init__(self, p_answers: dict):
        self.answers = p_answers
        self.queries = []

    def search(self, p_query: str) -> list:
        self.queries.append(p_query)
        return self.answers.get(p_query, [])


class PlaceGeocoderTest(unittest.TestCase):
    c_full: str = 'Testdorp, Voorbeeldprovincie, Nederland'

    def setUp(self):
        self.gramps = FakeGramps()
        self.addCleanup(self.gramps.close)
        add_places(self.gramps)

    def geocode(self, p_answers: dict, p_handle='P9005'):
        self.search = FakeSearch(p_answers)
        return geocoder.PlaceGeocoder(self.search, geo.PlaceIndex(self.gramps.cursor)).geocode(p_handle)

    def test_good_match(self):
        v_result = self.geocode({self.c_full: [make_hit()]})
        self.assertEqual(v_result['status'], geocoder.c_status_ok)
        self.assertEqual((v_result['latitude'], v_result['longitude']), (51.5, 5.0))
        self.assertEqual(v_result['notes'], '')

    def test_reduced_queries_are_tried_in_order_and_flagged(self):
        v_result = self.geocode({'Testdorp': [make_hit()]})
        self.assertEqual(self.search.queries, [self.c_full, 'Testdorp, Nederland', 'Testdorp'])
        self.assertEqual(v_result['status'], geocoder.c_status_check)
        self.assertIn('reduced query', v_result['notes'])
        self.assertIn('reduced query', self.geocode({'Testdorp, Nederland': [make_hit()]})['notes'])

    def test_suspicious_matches_are_flagged(self):
        for v_note, v_hits in (
                ('country mismatch', [make_hit(p_country='Frankrijk')]),
                ('km from the nearest known place', [make_hit(40.0, 5.0)]),
                ('very low OSM importance', [make_hit(p_importance=0.01)]),
                ('competing candidate', [make_hit(), make_hit(52.5, 5.0)])):
            with self.subTest(v_note):
                v_result = self.geocode({self.c_full: v_hits})
                self.assertEqual(v_result['status'], geocoder.c_status_check)
                self.assertIn(v_note, v_result['notes'])

    def test_harmless_second_candidates(self):
        # A church in the same village, and a far weaker match elsewhere
        v_hits = [make_hit(), make_hit(51.501, 5.0), make_hit(52.5, 5.0, p_importance=0.1)]
        self.assertEqual(self.geocode({self.c_full: v_hits})['status'], geocoder.c_status_ok)

    def test_country_names_in_another_language(self):
        self.assertEqual(self.geocode({self.c_full: [make_hit(p_country='Netherlands')]})['status'],
                         geocoder.c_status_ok)

    def test_region_is_flagged_as_a_centroid(self):
        v_result = self.geocode({'Voorbeeldprovincie, Nederland': [make_hit()]}, 'P9002')
        self.assertIn('centroid', v_result['notes'])

    def test_cemetery_inherits_without_a_request(self):
        self.gramps.add_place('P9010', 'Voorbeeldhof', gramps_db.c_place_type_custom, 'P9003', p_type_name='Cemetery')
        self.assertEqual(self.geocode({}, 'P9010')['status'], geocoder.c_status_inherits)
        self.assertEqual(self.search.queries, [])

    def test_nothing_found(self):
        self.assertEqual(self.geocode({})['status'], geocoder.c_status_inherits)
        self.gramps.add_place('P9011', 'Nergens', gramps_db.c_place_type_village)
        self.assertEqual(self.geocode({}, 'P9011')['status'], geocoder.c_status_failed)


class NominatimCacheTest(unittest.TestCase):
    def setUp(self):
        v_folder = tempfile.TemporaryDirectory()
        self.addCleanup(v_folder.cleanup)
        self.path = pathlib.Path(v_folder.name, 'cache.json')

        # Fail instead of reaching the network, and never really wait
        v_patch = mock.patch('chart.geocoder.urllib.request.urlopen', side_effect=AssertionError('network used'))
        self.urlopen = v_patch.start()
        self.addCleanup(v_patch.stop)
        v_patch = mock.patch('chart.geocoder.time.sleep')
        v_patch.start()
        self.addCleanup(v_patch.stop)

    def test_cached_answer_needs_no_request(self):
        self.path.write_text(json.dumps({'Testdorp': [make_hit()]}), encoding='utf-8')
        v_geocoder = geocoder.NominatimGeocoder(str(self.path))
        self.assertEqual(v_geocoder.search('Testdorp'), [make_hit()])
        self.assertEqual(v_geocoder.get_request_count(), 0)

    def test_answers_are_saved(self):
        self.urlopen.side_effect = None
        self.urlopen.return_value.__enter__.return_value.read.return_value = json.dumps([make_hit()])
        geocoder.NominatimGeocoder(str(self.path)).search('Testdorp')
        self.assertEqual(geocoder.NominatimGeocoder(str(self.path)).search('Testdorp'), [make_hit()])
        self.assertEqual(self.urlopen.call_count, 1)

    def test_failed_request_is_not_remembered(self):
        self.urlopen.side_effect = TimeoutError()
        with self.assertLogs(level='WARNING'):
            self.assertEqual(geocoder.NominatimGeocoder(str(self.path)).search('Testdorp'), [])
        self.assertFalse(self.path.exists())


if __name__ == '__main__':
    unittest.main()

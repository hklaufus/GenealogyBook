import datetime
import types
import unittest

import numpy

import gramps_db

from chart import balloon
from chart import camera
from chart import extract
from chart import signs
from chart import timeline
from chart import trajectory


class FakeFacts:
    """A fact table made of hand-written rows."""

    def __init__(self, p_rows=(), p_years=(1900, 1909)):
        self.rows = list(p_rows)
        self.years = p_years

    def get_rows(self):
        return self.rows

    def get_year_range(self):
        return self.years


def make_row(p_year, p_event_type=gramps_db.c_event_residence, p_latitude=52.0, p_longitude=5.0,
             p_provenance='gramps', p_person='I9001') -> dict:
    return {'person_handle': p_person, 'name': 'Jan Voorbeeld', 'generation': 1, 'event_type': p_event_type,
            'event_category': extract.get_event_category(p_event_type), 'label': '', 'place_handle': 'P9001',
            'date_start': datetime.date(p_year, 1, 1), 'date_end': None, 'date_precision': extract.c_precision_day,
            'latitude': p_latitude, 'longitude': p_longitude, 'coord_provenance': p_provenance}


def make_set(*p_rows) -> trajectory.TrajectorySet:
    v_member = types.SimpleNamespace(__generation__=1, __branch__='')
    v_cohort = types.SimpleNamespace(get_member=lambda p_handle: v_member if p_handle == 'I9001' else None)
    return trajectory.TrajectorySet(FakeFacts(p_rows), v_cohort)


class TimelineTest(unittest.TestCase):
    def test_vague_dates_go_to_the_middle(self):
        v_date = datetime.date(1900, 1, 1)
        self.assertEqual(timeline.date_to_decimal_year(v_date, extract.c_precision_day), 1900.0)
        self.assertEqual(timeline.date_to_decimal_year(v_date, extract.c_precision_year), 1900.5)
        self.assertAlmostEqual(timeline.date_to_decimal_year(v_date, extract.c_precision_month), 1900 + 1 / 24)
        self.assertIsNone(timeline.date_to_decimal_year(v_date, extract.c_precision_none))
        self.assertIsNone(timeline.date_to_decimal_year(None, extract.c_precision_day))

    def test_range_uses_its_midpoint(self):
        v_row = make_row(1900)
        self.assertEqual(timeline.get_moment(v_row), 1900.0)
        v_row['date_end'] = datetime.date(1910, 1, 1)
        self.assertEqual(timeline.get_moment(v_row), 1905.0)

    def test_frames(self):
        v_timeline = timeline.Timeline(FakeFacts(), p_frames_per_year=4, p_frames_per_second=20)
        self.assertEqual(len(v_timeline), 40)  # the last year is shown in full
        self.assertEqual(v_timeline.get_duration_seconds(), 2.0)
        self.assertEqual(v_timeline.get_moment(1), 1900.25)
        self.assertEqual(v_timeline.get_year_label(5), '1901')
        # Frames outside the film are clamped to it
        self.assertEqual(v_timeline.get_moment(-5), 1900.0)
        self.assertEqual(v_timeline.get_moment(999), 1909.75)

    def test_chosen_years(self):
        self.assertEqual(timeline.Timeline(FakeFacts(), p_from_year=1905, p_to_year=1907).get_moments()[0], 1905.0)
        # An impossible choice still gives one year of film
        self.assertEqual(len(timeline.Timeline(FakeFacts(), 4, p_from_year=1905, p_to_year=1900)), 4)


class TrajectoryTest(unittest.TestCase):
    def test_person_stays_until_the_next_record(self):
        v_set = make_set(make_row(1900, gramps_db.c_event_birth),
                         make_row(1920, p_latitude=53.0, p_provenance='geocache-auto'),
                         make_row(1950, gramps_db.c_event_death, p_latitude=53.0))
        v_trajectory = v_set.get_trajectories()['I9001']
        self.assertEqual(v_trajectory.get_position(1919.9), (52.0, 5.0, True))
        self.assertEqual(v_trajectory.get_position(1920.0), (53.0, 5.0, False))
        self.assertIsNone(v_trajectory.get_position(1899.9))
        self.assertIsNone(v_trajectory.get_position(1950.0))
        self.assertTrue(v_trajectory.is_alive(1949.9))
        self.assertFalse(v_trajectory.is_alive(1950.0))
        self.assertEqual([v_position['latitude'] for v_position in v_set.get_positions(1930.0)], [53.0])

    def test_unknown_death_gets_an_assumed_lifespan(self):
        v_trajectory = make_set(make_row(1800, gramps_db.c_event_birth)).get_trajectories()['I9001']
        self.assertTrue(v_trajectory.is_alive(1874.9))
        self.assertFalse(v_trajectory.is_alive(1875.0))

    def test_only_real_moves_are_drawn(self):
        v_set = make_set(make_row(1900, gramps_db.c_event_birth), make_row(1910, p_latitude=52.01),
                         make_row(1920, p_latitude=53.0))
        self.assertEqual(v_set.get_active_migrations(1919.9), [])
        (v_move, v_progress, v_alpha), = v_set.get_active_migrations(1921.5)
        self.assertEqual((v_move.__from_latitude__, v_move.__to_latitude__), (52.01, 53.0))
        self.assertEqual((v_progress, v_alpha), (0.5, 1.0))
        (_, v_progress, v_alpha), = v_set.get_active_migrations(1924.0)
        self.assertEqual((v_progress, v_alpha), (1.0, 0.5))
        self.assertEqual(v_set.get_active_migrations(1925.1), [])

    def test_unplaced_and_impossible_rows(self):
        self.assertEqual(make_set(make_row(1900, p_latitude=None, p_longitude=None)).get_trajectories(), {})
        self.assertEqual(make_set(make_row(190)).get_events(), [])

    def test_event_selection(self):
        v_set = make_set(make_row(1920), make_row(1900, gramps_db.c_event_birth))
        self.assertEqual([v_event['moment'] for v_event in v_set.get_events()], [1900.0, 1920.0])
        self.assertEqual(len(v_set.get_events({extract.c_category_vital})), 1)
        self.assertEqual(len(v_set.get_events_between(1900.0, 1920.0)), 1)
        (_, v_freshness), = v_set.get_recent_events(1901.0, 4.0)
        self.assertEqual(v_freshness, 0.75)


class CameraTest(unittest.TestCase):
    c_aspect: float = 16 / 9

    def make_camera(self, *p_rows):
        v_timeline = timeline.Timeline(FakeFacts(p_years=(1900, 1959)), p_frames_per_year=2)
        return camera.Camera(v_timeline, make_set(*p_rows), self.c_aspect), v_timeline

    def test_weighted_percentile(self):
        self.assertEqual(camera.weighted_percentile([3.0, 1.0, 2.0], [1, 1, 1], 100), 3.0)
        v_even = camera.weighted_percentile([0.0, 10.0], [1, 1], 75)
        self.assertGreater(camera.weighted_percentile([0.0, 10.0], [1, 9], 75), v_even)

    def test_smoothing(self):
        numpy.testing.assert_allclose(camera.smooth_forward_backward([4.0] * 5, 0.3), [4.0] * 5)
        self.assertEqual(len(camera.smooth_forward_backward([], 0.3)), 0)
        v_steps = numpy.diff(camera.smooth_forward_backward([0.0] * 20 + [10.0] * 20, 0.3))
        self.assertLess(v_steps.max(), 5.0)
        self.assertGreaterEqual(v_steps.min(), 0.0)

    def test_still_person_is_centred(self):
        v_camera, v_timeline = self.make_camera(make_row(1900, gramps_db.c_event_birth))
        self.assertEqual(len(v_camera.get_extents()), len(v_timeline))
        v_west, v_east, v_south, v_north = v_camera.get_extent(0)
        self.assertAlmostEqual((v_west + v_east) / 2, 5.0)
        self.assertAlmostEqual((v_south + v_north) / 2, 52.0)
        self.assertAlmostEqual(v_east - v_west, camera.c_minimum_width_degrees)
        # A degree of longitude is shorter than one of latitude, so the frame is corrected for it
        v_ratio = (v_east - v_west) * numpy.cos(numpy.radians(52.0)) / (v_north - v_south)
        self.assertAlmostEqual(v_ratio, self.c_aspect)
        self.assertEqual(v_camera.get_extent(9999), v_camera.get_extents()[-1])

    def test_mover_stays_in_view(self):
        v_rows = (make_row(1900, gramps_db.c_event_birth), make_row(1930, p_latitude=48.0, p_longitude=15.0))
        v_camera, v_timeline = self.make_camera(*v_rows)
        v_trajectory = make_set(*v_rows).get_trajectories()['I9001']
        for v_frame, v_moment in enumerate(v_timeline.get_moments()):
            if 1929.0 <= v_moment <= 1934.0:
                continue  # while the camera travels, both ends compete for the view
            v_latitude, v_longitude, _ = v_trajectory.get_position(v_moment)
            v_west, v_east, v_south, v_north = v_camera.get_extent(v_frame)
            self.assertTrue(v_west <= v_longitude <= v_east and v_south <= v_latitude <= v_north, v_moment)


class LabelTest(unittest.TestCase):
    def test_signs(self):
        self.assertEqual(signs.get_sign(gramps_db.c_event_death), '†')
        self.assertEqual(signs.get_sign(gramps_db.c_event_occupation), '')

    def test_sign_fades_in_and_out(self):
        v_timeline = timeline.Timeline(FakeFacts(), p_frames_per_year=5, p_frames_per_second=25)
        # At 5 years per second a sign appears 1.5 years early, holds 8 years and fades in 4.5
        for v_age, v_alpha in ((-2.0, 0.0), (-0.75, 0.5), (0.0, 1.0), (8.0, 1.0), (10.25, 0.5), (13.0, 0.0)):
            with self.subTest(v_age):
                self.assertAlmostEqual(signs.get_alpha(v_age, v_timeline), v_alpha)
        self.assertAlmostEqual(signs.get_total_window_years(v_timeline), 14.0)

    def test_label_boxes(self):
        self.assertEqual(balloon.get_overlap_area((0, 0, 4, 4), (2, 3, 6, 8)), 2.0)
        self.assertEqual(balloon.get_overlap_area((0, 0, 4, 4), (4, 0, 8, 4)), 0.0)
        self.assertGreater(balloon.estimate_box('Jan Voorbeeld', 8)[0], balloon.estimate_box('Jan', 8)[0])


if __name__ == '__main__':
    unittest.main()

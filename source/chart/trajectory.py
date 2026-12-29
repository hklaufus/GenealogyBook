import logging

import gramps_db

from . import extract
from . import timeline as timeline_module

# How long a person stays on the map when their death is unrecorded. Most of the tree
# is pre-modern, so an open-ended life would leave ghosts standing on the map forever.
c_assumed_lifespan_years: float = 75.0

# A move is drawn as an arc over this many years, then the arc fades
c_migration_draw_years: float = 3.0
c_migration_fade_years: float = 2.0

# Below this, two places are the same place and no arc is drawn
c_minimum_move_degrees: float = 0.02


class Segment:
    """A stretch of time during which one person is in one place."""

    __start__: float = None
    __end__: float = None
    __latitude__: float = None
    __longitude__: float = None
    __place_handle__: str = None
    __verified__: bool = True

    def __init__(self, p_start: float, p_end: float, p_latitude: float, p_longitude: float,
                 p_place_handle: str, p_verified: bool = True):
        self.__start__ = p_start
        self.__end__ = p_end
        self.__latitude__ = p_latitude
        self.__longitude__ = p_longitude
        self.__place_handle__ = p_place_handle
        self.__verified__ = p_verified


class Migration:
    """One move between two places."""

    __moment__: float = None
    __from_latitude__: float = None
    __from_longitude__: float = None
    __to_latitude__: float = None
    __to_longitude__: float = None
    __person_handle__: str = None
    __generation__: int = None

    def __init__(self, p_moment: float, p_from: tuple, p_to: tuple,
                 p_person_handle: str, p_generation: int):
        self.__moment__ = p_moment
        self.__from_latitude__, self.__from_longitude__ = p_from
        self.__to_latitude__, self.__to_longitude__ = p_to
        self.__person_handle__ = p_person_handle
        self.__generation__ = p_generation


class Trajectory:
    """
    Where one person is, for every moment they are alive.

    A life is piecewise constant: the person sits where they were last recorded until
    the next record moves them. That is a weaker claim than a continuous path, and it is
    the only one the data supports - Gramps records events, not itineraries.
    """

    __person_handle__: str = None
    __name__: str = None
    __generation__: int = None
    __branch__: str = None
    __segments__: list = None
    __birth__: float = None
    __death__: float = None

    def __init__(self, p_person_handle: str, p_name: str, p_generation: int, p_branch: str):
        self.__person_handle__ = p_person_handle
        self.__name__ = p_name
        self.__generation__ = p_generation
        self.__branch__ = p_branch
        self.__segments__ = []

    def get_position(self, p_moment: float) -> tuple | None:
        """
        Where this person is at a given moment.

        :param p_moment: decimal year
        :return: (latitude, longitude, verified), or None when not alive or unplaced
        """

        for v_segment in self.__segments__:
            if v_segment.__start__ <= p_moment < v_segment.__end__:
                return v_segment.__latitude__, v_segment.__longitude__, v_segment.__verified__

        return None

    def is_alive(self, p_moment: float) -> bool:
        """
        :param p_moment:
        :return: bool
        """

        if (self.__birth__ is None) or (self.__death__ is None):
            return False

        return self.__birth__ <= p_moment < self.__death__


class TrajectorySet:
    """
    Every person's path through the film, built once from the fact table.

    Doing this up front rather than per frame is what lets the renderer ask a cheap
    question - who is where now - instead of re-deriving it 1800 times.
    """

    __trajectories__: dict = None
    __migrations__: list = None
    __events__: list = None

    def __init__(self, p_fact_table, p_cohort):
        self.__trajectories__ = {}
        self.__migrations__ = []
        self.__events__ = []

        self.__build__(p_fact_table, p_cohort)

    def __build__(self, p_fact_table, p_cohort) -> None:
        """
        :param p_fact_table: FactTable
        :param p_cohort: Cohort
        :return: None
        """

        v_by_person: dict = {}

        for v_row in p_fact_table.get_rows():
            if len(extract.get_date_problems(v_row)) > 0:
                continue

            v_moment = timeline_module.get_moment(v_row)
            if v_moment is None:
                continue

            v_by_person.setdefault(v_row['person_handle'], []).append((v_moment, v_row))

            if v_row['latitude'] is not None:
                self.__events__.append({
                    'moment': v_moment,
                    'latitude': v_row['latitude'],
                    'longitude': v_row['longitude'],
                    'category': v_row['event_category'],
                    'event_type': v_row['event_type'],
                    'person_name': v_row['name'],
                    'generation': v_row['generation'],
                    'person_handle': v_row['person_handle'],
                    'label': v_row['label']})

        for v_person_handle, v_entries in v_by_person.items():
            v_entries.sort(key=lambda v_item: v_item[0])
            v_member = p_cohort.get_member(v_person_handle)
            if v_member is None:
                continue

            v_trajectory = Trajectory(
                p_person_handle=v_person_handle,
                p_name=v_entries[0][1]['name'],
                p_generation=v_member.__generation__,
                p_branch=v_member.__branch__)

            self.__fill_trajectory__(v_trajectory, v_entries)

            if len(v_trajectory.__segments__) > 0:
                self.__trajectories__[v_person_handle] = v_trajectory

        self.__events__.sort(key=lambda v_item: v_item['moment'])
        self.__migrations__.sort(key=lambda v_item: v_item.__moment__)

        logging.info(f'Trajectories: {len(self.__trajectories__)} persons, '
                     f'{len(self.__migrations__)} moves, {len(self.__events__)} placed events')

    def __fill_trajectory__(self, p_trajectory: Trajectory, p_entries: list) -> None:
        """
        Turns one person's ordered facts into segments and moves.

        :param p_trajectory:
        :param p_entries: list of (moment, row), sorted
        :return: None
        """

        v_birth = None
        v_death = None

        for v_moment, v_row in p_entries:
            if v_row['event_type'] == gramps_db.c_event_birth:
                v_birth = v_moment if v_birth is None else min(v_birth, v_moment)
            elif v_row['event_type'] in (gramps_db.c_event_death, gramps_db.c_event_burial):
                v_death = v_moment if v_death is None else max(v_death, v_moment)

        v_placed = [(v_moment, v_row) for v_moment, v_row in p_entries if v_row['latitude'] is not None]

        if len(v_placed) == 0:
            return

        if v_birth is None:
            v_birth = v_placed[0][0]
        if v_death is None:
            v_death = max(v_placed[-1][0], v_birth) + c_assumed_lifespan_years

        # A death before the first placed event means the dates disagree; trust the events
        if v_death <= v_birth:
            v_death = v_birth + c_assumed_lifespan_years

        p_trajectory.__birth__ = v_birth
        p_trajectory.__death__ = v_death

        # The person is wherever they were first recorded, from birth onwards
        v_start = v_birth
        v_previous = None

        for v_index, (v_moment, v_row) in enumerate(v_placed):
            v_end = v_placed[v_index + 1][0] if v_index + 1 < len(v_placed) else v_death
            v_end = max(v_end, v_start)

            p_trajectory.__segments__.append(Segment(
                p_start=v_start,
                p_end=v_end,
                p_latitude=v_row['latitude'],
                p_longitude=v_row['longitude'],
                p_place_handle=v_row['place_handle'],
                p_verified=v_row['coord_provenance'] != 'geocache-auto'))

            if v_previous is not None:
                v_moved = (abs(v_previous[0] - v_row['latitude']) > c_minimum_move_degrees
                           or abs(v_previous[1] - v_row['longitude']) > c_minimum_move_degrees)
                if v_moved:
                    self.__migrations__.append(Migration(
                        p_moment=v_moment,
                        p_from=(v_previous[0], v_previous[1]),
                        p_to=(v_row['latitude'], v_row['longitude']),
                        p_person_handle=p_trajectory.__person_handle__,
                        p_generation=p_trajectory.__generation__))

            v_previous = (v_row['latitude'], v_row['longitude'])
            v_start = v_end

    #
    # Access
    #

    def get_positions(self, p_moment: float) -> list:
        """
        Everyone on the map at a given moment.

        :param p_moment: decimal year
        :return: list of dicts with latitude, longitude, generation, verified, name
        """

        v_positions = []

        for v_trajectory in self.__trajectories__.values():
            v_position = v_trajectory.get_position(p_moment)
            if v_position is None:
                continue

            v_positions.append({
                'latitude': v_position[0],
                'longitude': v_position[1],
                'verified': v_position[2],
                'generation': v_trajectory.__generation__,
                'branch': v_trajectory.__branch__,
                'name': v_trajectory.__name__,
                'person_handle': v_trajectory.__person_handle__})

        return v_positions

    def get_active_migrations(self, p_moment: float) -> list:
        """
        Moves that should currently be drawn, with how far along each one is.

        :param p_moment:
        :return: list of (Migration, progress 0..1, alpha 0..1)
        """

        v_active = []

        for v_migration in self.__migrations__:
            v_age = p_moment - v_migration.__moment__

            if v_age < 0.0:
                continue
            if v_age > (c_migration_draw_years + c_migration_fade_years):
                continue

            v_progress = min(v_age / c_migration_draw_years, 1.0)

            if v_age <= c_migration_draw_years:
                v_alpha = 1.0
            else:
                v_alpha = 1.0 - (v_age - c_migration_draw_years) / c_migration_fade_years

            v_active.append((v_migration, v_progress, max(v_alpha, 0.0)))

        return v_active

    def get_events(self, p_categories: set = None) -> list:
        """
        The placed events, optionally limited to certain categories.

        Labels default to the life events - births, marriages, deaths - because those
        are what a viewer is looking for. Labelling every recorded residence and
        occupation as well would bury them.

        :param p_categories: set of extract.c_category_* values, or None for all
        :return: list[dict]
        """

        if p_categories is None:
            return self.__events__

        return [v_event for v_event in self.__events__ if v_event['category'] in p_categories]

    def get_events_between(self, p_from: float, p_to: float) -> list:
        """
        Placed events falling in a time window.

        :param p_from:
        :param p_to:
        :return: list[dict]
        """

        return [v_event for v_event in self.__events__ if p_from <= v_event['moment'] < p_to]

    def get_recent_events(self, p_moment: float, p_window_years: float) -> list:
        """
        Events close enough in time to still be worth showing.

        :param p_moment:
        :param p_window_years:
        :return: list of (event, freshness 1..0)
        """

        v_recent = []

        for v_event in self.__events__:
            v_age = p_moment - v_event['moment']
            if 0.0 <= v_age <= p_window_years:
                v_recent.append((v_event, 1.0 - v_age / p_window_years))

        return v_recent

    def get_trajectories(self) -> dict:
        """
        :return: dict handle -> Trajectory
        """

        return self.__trajectories__

    def get_generation_range(self) -> tuple:
        """
        :return: (min generation, max generation)
        """

        v_generations = [v_trajectory.__generation__ for v_trajectory in self.__trajectories__.values()]

        if len(v_generations) == 0:
            return 1, 1

        return min(v_generations), max(v_generations)

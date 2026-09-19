import csv
import datetime
import logging

import gramps_db
import language

c_category_vital: str = 'vital'
c_category_family: str = 'family'
c_category_education: str = 'education'
c_category_profession: str = 'profession'
c_category_residence: str = 'residence'
c_category_other: str = 'other'

c_precision_day: str = 'day'
c_precision_month: str = 'month'
c_precision_year: str = 'year'
c_precision_none: str = 'none'

# A date outside this window is almost certainly a typo rather than a record. One
# mistyped year would otherwise stretch the timeline across two millennia and leave
# the camera zoomed out to nothing for the whole film.
c_plausible_year_floor: int = 1400
c_plausible_year_margin: int = 5

# Two coordinates closer than this are the same place for drawing purposes: about a
# kilometre, which is within one village
c_same_place_degrees: float = 0.01

c_fact_fields: list[str] = [
    'person_handle', 'person_gramps_id', 'name', 'generation', 'branch', 'path', 'relation',
    'event_handle', 'event_gramps_id', 'event_type', 'event_type_name', 'event_category',
    'role', 'role_name', 'label',
    'date_start', 'date_end', 'date_precision', 'date_modifier', 'sort_value',
    'place_handle', 'place_gramps_id', 'place_name', 'place_label', 'place_type',
    'latitude', 'longitude', 'coord_level', 'coord_provenance', 'coord_radius_km', 'coord_inherited']


def get_event_category(p_event_type: int) -> str:
    """
    Which group of the person chapter an event belongs to, reusing the groupings the
    book already defines.

    :param p_event_type:
    :return: str
    """

    if p_event_type in gramps_db.c_vital_events_set:
        return c_category_vital

    if p_event_type in gramps_db.c_family_events_set:
        return c_category_family

    if p_event_type in gramps_db.c_education_events_set:
        return c_category_education

    if p_event_type in gramps_db.c_professional_events_set:
        return c_category_profession

    if p_event_type in gramps_db.c_residential_events_set:
        return c_category_residence

    return c_category_other


def get_date_precision(p_date) -> str:
    """
    How precisely a Gramps date is known, read from which parts of dateval are set.

    :param p_date: date.Date
    :return: str
    """

    if (p_date is None) or (p_date.__dateval__ is None) or (len(p_date.__dateval__) < 3):
        return c_precision_none

    v_day, v_month, v_year = p_date.__dateval__[0], p_date.__dateval__[1], p_date.__dateval__[2]

    if v_year == 0:
        return c_precision_none

    if v_month == 0:
        return c_precision_year

    if v_day == 0:
        return c_precision_month

    return c_precision_day


def get_date_problems(p_row: dict) -> list:
    """
    Reasons to distrust the dates on a fact row.

    :param p_row:
    :return: list[str], empty when the dates are usable
    """

    v_problems = []
    v_ceiling = datetime.date.today().year + c_plausible_year_margin

    for v_field, v_description in (('date_start', 'start'), ('date_end', 'end')):
        v_date = p_row[v_field]
        if v_date is None:
            continue

        if v_date.year < c_plausible_year_floor:
            v_problems.append(f'{v_description} year {v_date.year} is before {c_plausible_year_floor}')
        elif v_date.year > v_ceiling:
            v_problems.append(f'{v_description} year {v_date.year} is in the future')

    if (p_row['date_start'] is not None) and (p_row['date_end'] is not None):
        if p_row['date_end'] < p_row['date_start']:
            v_problems.append('the end date precedes the start date')

    return v_problems


class FactTable:
    """
    Every dated or placeable thing that happened to the cohort, as one flat table.

    This is the only module that reads the Gramps data model. Everything downstream -
    trajectories, camera, rendering - works from these rows, so the render loop never
    touches the database and the pipeline can be iterated on without it.
    """

    __rows__: list = None
    __cohort__ = None
    __cache__ = None
    __place_index__ = None
    __suppressed_events__: int = 0
    __suppressed_places__: int = 0

    def __init__(self, p_cohort, p_cache, p_place_index):
        self.__cohort__ = p_cohort
        self.__cache__ = p_cache
        self.__place_index__ = p_place_index
        self.__rows__ = []
        self.__suppressed_events__ = 0
        self.__suppressed_places__ = 0

        self.__build__()

    def __build__(self) -> None:
        """
        Walks the cohort and collects their own events plus the events of the families
        they are a partner in.

        :return: None
        """

        v_seen: set = set()

        for v_handle, v_member in self.__cohort__.get_members().items():
            v_person = self.__cache__.get_person(v_handle)
            if v_person is None:
                continue

            for v_event_ref in v_person.__event_ref_list__:
                self.__add_event__(v_member, v_person, v_event_ref, v_seen)

            for v_family_handle in v_person.__family_list__:
                v_family = self.__cache__.get_family(v_family_handle)
                if v_family is None:
                    continue

                for v_event_ref in v_family.__event_ref_list__:
                    self.__add_event__(v_member, v_person, v_event_ref, v_seen)

        self.__rows__.sort(key=lambda v_row: (v_row['sort_value'] or 0, v_row['person_gramps_id']))

        logging.info(f'Facts: {len(self.__rows__)} rows, '
                     f'{self.__suppressed_events__} events and {self.__suppressed_places__} places suppressed as private')

    def __add_event__(self, p_member, p_person, p_event_ref, p_seen: set) -> None:
        """
        Turns one event reference into a row, if it is usable.

        :param p_member: CohortMember
        :param p_person: person.Person
        :param p_event_ref: event_ref.EventRef
        :param p_seen: set of (person handle, event handle) already added
        :return: None
        """

        v_event = p_event_ref.get_event()
        if (v_event is None) or (v_event.__handle__ is None):
            return

        v_key = (p_member.__handle__, v_event.__handle__)
        if v_key in p_seen:
            return
        p_seen.add(v_key)

        if v_event.__private__:
            self.__suppressed_events__ = self.__suppressed_events__ + 1
            return

        v_role = p_event_ref.get_role()
        v_role_value = v_role.get_value() if v_role is not None else gramps_db.c_role_unknown
        v_event_type = v_event.get_type().get_value()

        v_date = v_event.get_date()
        v_precision = get_date_precision(v_date)
        v_date_start = v_date.get_start_date() if v_date is not None else None
        v_date_end = v_date.get_end_date() if v_date is not None else None

        v_place = v_event.get_place()
        v_place_handle = v_place.__handle__ if v_place is not None else None

        if v_place_handle is not None:
            if v_place.__private__ or self.__place_index__.is_private(v_place_handle):
                self.__suppressed_places__ = self.__suppressed_places__ + 1
                v_place_handle = None

        # A row with neither a date nor a place cannot be animated
        if (v_precision == c_precision_none) and (v_place_handle is None):
            return

        v_coordinate = self.__place_index__.resolve(v_place_handle) if v_place_handle is not None else None
        v_place_record = self.__place_index__.get_place(v_place_handle) if v_place_handle is not None else None

        self.__rows__.append({
            'person_handle': p_member.__handle__,
            'person_gramps_id': p_member.__gramps_id__,
            'name': (p_person.__given_names__ + ' ' + p_person.__surname__).strip(),
            'generation': p_member.__generation__,
            'branch': p_member.__branch__,
            'path': p_member.__path__,
            'relation': p_member.__relation__,

            'event_handle': v_event.__handle__,
            'event_gramps_id': v_event.__gramps_id__,
            'event_type': v_event_type,
            'event_type_name': gramps_db.c_event_type_dict.get(v_event_type, 'Unknown'),
            'event_category': get_event_category(v_event_type),
            'role': v_role_value,
            'role_name': gramps_db.c_role_dict.get(v_role_value, 'Unknown'),
            'label': self.__make_label__(p_person, v_event_type),

            'date_start': v_date_start,
            'date_end': v_date_end,
            'date_precision': v_precision,
            'date_modifier': v_date.__modifier__ if v_date is not None else None,
            'sort_value': v_date.__sortval__ if v_date is not None else None,

            'place_handle': v_place_handle,
            'place_gramps_id': v_place_record['gramps_id'] if v_place_record is not None else '',
            'place_name': v_place_record['name'] if v_place_record is not None else '',
            'place_label': self.__place_index__.get_label(v_place_handle) if v_place_handle is not None else '',
            'place_type': self.__place_index__.get_type_name(v_place_handle) if v_place_handle is not None else '',

            'latitude': v_coordinate.__latitude__ if v_coordinate is not None else None,
            'longitude': v_coordinate.__longitude__ if v_coordinate is not None else None,
            'coord_level': self.__place_index__.get_type_name(v_coordinate.__source_handle__) if v_coordinate is not None else '',
            'coord_provenance': v_coordinate.__provenance__ if v_coordinate is not None else '',
            'coord_radius_km': v_coordinate.get_radius_km() if v_coordinate is not None else None,
            'coord_inherited': v_coordinate.__inherited__ if v_coordinate is not None else False})

    @staticmethod
    def __make_label__(p_person, p_event_type: int) -> str:
        """
        Short balloon text, e.g. "Geboorte Jan Voorbeeld".

        Deliberately not the Gramps generated description, which repeats the place and
        date that the map and the clock already show.

        :param p_person: person.Person
        :param p_event_type:
        :return: str
        """

        v_type_name = gramps_db.c_event_type_dict.get(p_event_type, 'Unknown')

        # A short name, because this has to fit on a map. Gramps' call name is the one
        # the family actually used; failing that the first given name will do. Printing
        # every given name makes a label wide enough to cover a province.
        v_given = (p_person.__call_name__ or '').strip()
        if len(v_given) == 0:
            v_parts = (p_person.__given_names__ or '').split()
            v_given = v_parts[0] if len(v_parts) > 0 else ''

        v_name = (v_given + ' ' + (p_person.__surname__ or '')).strip()

        return (language.translate(v_type_name) + ' ' + v_name).strip()

    #
    # Access
    #

    def __len__(self) -> int:
        return len(self.__rows__)

    def get_rows(self) -> list:
        """
        :return: list[dict]
        """

        return self.__rows__

    def get_placed_rows(self) -> list:
        """
        Rows that have both a coordinate and a date, i.e. the ones that can be animated.

        :return: list[dict]
        """

        return [v_row for v_row in self.__rows__
                if (v_row['latitude'] is not None) and (v_row['date_precision'] != c_precision_none)]

    def get_year_range(self) -> tuple:
        """
        Earliest and latest plausible year in the table.

        Suspect dates are left out deliberately: see get_suspect_rows().

        :return: (int, int), or (None, None) when nothing is dated
        """

        v_years = []
        for v_row in self.__rows__:
            if len(get_date_problems(v_row)) > 0:
                continue

            for v_field in ('date_start', 'date_end'):
                if v_row[v_field] is not None:
                    v_years.append(v_row[v_field].year)

        if len(v_years) == 0:
            return None, None

        return min(v_years), max(v_years)

    def get_suspect_rows(self) -> list:
        """
        Rows whose dates cannot be right, each with the reason.

        These are data-entry errors in Gramps, not something the chart can fix, and a
        single one distorts the whole timeline. Reporting them is the point.

        :return: list of (row, list of problems)
        """

        v_suspect = []
        for v_row in self.__rows__:
            v_problems = get_date_problems(v_row)
            if len(v_problems) > 0:
                v_suspect.append((v_row, v_problems))

        return v_suspect

    def get_suppressed_counts(self) -> dict:
        """
        :return: dict
        """

        return {'events': self.__suppressed_events__, 'places': self.__suppressed_places__}

    def write_csv(self, p_path: str) -> None:
        """
        Writes the fact table, so it can be inspected in a spreadsheet.

        :param p_path:
        :return: None
        """

        with open(p_path, 'w', newline='', encoding='utf-8') as v_file:
            v_writer = csv.DictWriter(v_file, fieldnames=c_fact_fields, delimiter=';', extrasaction='ignore')
            v_writer.writeheader()

            for v_row in self.__rows__:
                v_output = dict(v_row)
                for v_field in ('date_start', 'date_end'):
                    if isinstance(v_output[v_field], datetime.date):
                        v_output[v_field] = v_output[v_field].isoformat()
                    else:
                        v_output[v_field] = ''
                v_writer.writerow(v_output)

        logging.info(f'Wrote {len(self.__rows__)} facts to {p_path}')


class KinshipEdge:
    """A line from where a couple married to where their child was born."""

    __moment__: float = None
    __from_latitude__: float = None
    __from_longitude__: float = None
    __to_latitude__: float = None
    __to_longitude__: float = None
    __generation__: int = None
    __child_handle__: str = None

    def __init__(self, p_moment: float, p_from: tuple, p_to: tuple,
                 p_generation: int, p_child_handle: str):
        self.__moment__ = p_moment
        self.__from_latitude__, self.__from_longitude__ = p_from
        self.__to_latitude__, self.__to_longitude__ = p_to
        self.__generation__ = p_generation
        self.__child_handle__ = p_child_handle


def build_kinship_edges(p_cohort, p_cache, p_place_index, p_fact_table) -> list:
    """
    Links each birth back to where its parents were born.

    Without these the film is a map of dots that happen to be related; with them the
    movement of the lineage itself is visible, which is what the film is about.

    The first version of this drew the line from the parents' *marriage* place instead,
    as the design said. Measured on this database that yields 132 candidate edges of
    which only 37 survive, because 95 children were born within a kilometre of where
    their parents married - most couples simply settle and stay. Anchoring on the
    parents' birth places instead gives 288 candidates and 172 usable edges, and says
    something more interesting: not where a family formed, but how far the next
    generation started from the last.

    An edge is emitted only when both ends are known and are actually different places,
    since a zero-length edge is nothing but clutter.

    :param p_cohort: Cohort
    :param p_cache: GrampsCache
    :param p_place_index: PlaceIndex
    :param p_fact_table: FactTable
    :return: list[KinshipEdge]
    """

    from . import timeline as timeline_module  # imported here: timeline imports this module

    v_births: dict = {}
    for v_row in p_fact_table.get_rows():
        if v_row['event_type'] != gramps_db.c_event_birth:
            continue
        if v_row['latitude'] is None:
            continue

        v_moment = timeline_module.get_moment(v_row)
        v_births[v_row['person_handle']] = (v_moment, v_row['latitude'], v_row['longitude'])

    v_edges = []
    v_no_parent_birth = 0
    v_same_place = 0

    for v_handle, v_member in p_cohort.get_members().items():
        v_birth = v_births.get(v_handle)
        if (v_birth is None) or (v_birth[0] is None):
            continue

        v_person = p_cache.get_person(v_handle)
        if v_person is None:
            continue

        for v_parent_handle in (v_person.get_father_handle(), v_person.get_mother_handle()):
            if v_parent_handle is None:
                continue

            v_parent_birth = v_births.get(v_parent_handle)
            if v_parent_birth is None:
                v_no_parent_birth = v_no_parent_birth + 1
                continue

            if (abs(v_parent_birth[1] - v_birth[1]) < c_same_place_degrees) \
                    and (abs(v_parent_birth[2] - v_birth[2]) < c_same_place_degrees):
                v_same_place = v_same_place + 1
                continue

            v_edges.append(KinshipEdge(
                p_moment=v_birth[0],
                p_from=(v_parent_birth[1], v_parent_birth[2]),
                p_to=(v_birth[1], v_birth[2]),
                p_generation=v_member.__generation__,
                p_child_handle=v_handle))

    v_edges.sort(key=lambda v_edge: v_edge.__moment__)

    logging.info(f'Kinship: {len(v_edges)} edges from a parent\'s birthplace to a child\'s, '
                 f'{v_same_place} skipped as the same place, '
                 f'{v_no_parent_birth} parents without a placed birth')

    return v_edges

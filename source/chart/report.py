import csv
import json
import logging

from pathlib import Path

from . import extract
from . import geo
from . import geocoder as geocoder_module

c_geocache_header_lines: list[str] = [
    '# Coordinates auto-filled from OpenStreetMap Nominatim (https://nominatim.openstreetmap.org).',
    '# Map data (c) OpenStreetMap contributors, ODbL: https://www.openstreetmap.org/copyright',
    '# THESE COORDINATES ARE NOT VERIFIED. Check each row, then transfer it into Gramps.',
    '# Put your initials or a date in the "checked" column; rows marked that way are',
    '# never overwritten when this file is regenerated.',
    '# status: OK = every automatic plausibility check passed, CHECK = see notes,',
    '#         FAILED = the geocoder found nothing.']


def count_events_per_place(p_cursor) -> tuple[dict, dict]:
    """
    How many events refer to each place, across the whole database.

    Database-wide rather than cohort-only on purpose: the worksheet exists to get
    coordinates into Gramps, and a coordinate is worth adding regardless of which
    branch of the tree happens to need it today.

    :param p_cursor:
    :return: (dated event count per place handle, all event count per place handle)
    """

    v_dated: dict = {}
    v_all: dict = {}

    p_cursor.execute('SELECT json_data FROM event')
    for (v_json_data,) in p_cursor.fetchall():
        if v_json_data is None:
            continue

        v_event_data = json.loads(v_json_data)
        v_place_handle = v_event_data.get('place')
        if not v_place_handle:
            continue

        v_all[v_place_handle] = v_all.get(v_place_handle, 0) + 1

        v_date = v_event_data.get('date')
        if v_date and v_date.get('dateval') and v_date['dateval'][2]:
            v_dated[v_place_handle] = v_dated.get(v_place_handle, 0) + 1

    return v_dated, v_all


class CoverageReport:
    """
    Says what the chart can and cannot show, and fills the gaps it can.

    Two jobs. First, print how much of the cohort is placeable, so the sparseness of
    the map is a known quantity rather than a surprise. Second, write the geocache
    worksheet: every place with no coordinate anywhere in its chain, auto-filled from
    Nominatim, clearly marked, ordered so the most valuable checks come first.
    """

    __cursor__ = None
    __place_index__ = None
    __cohort__ = None
    __fact_table__ = None
    __dated_events__: dict = None
    __all_events__: dict = None

    def __init__(self, p_cursor, p_place_index, p_cohort, p_fact_table):
        self.__cursor__ = p_cursor
        self.__place_index__ = p_place_index
        self.__cohort__ = p_cohort
        self.__fact_table__ = p_fact_table
        self.__dated_events__, self.__all_events__ = count_events_per_place(p_cursor)

    #
    # Printed report
    #

    def print_report(self) -> None:
        """
        Writes the coverage summary to the log.

        :return: None
        """

        self.__print_cohort_section__()
        self.__print_coverage_section__()
        self.__print_suspect_date_section__()
        self.__print_gap_section__()

    def __print_cohort_section__(self) -> None:
        v_counts = self.__cohort__.get_generation_counts()
        v_suppressed = self.__fact_table__.get_suppressed_counts()

        print('')
        print('=== Cohort ===')
        print(f'persons in the chart            : {len(self.__cohort__)}')
        print(f'persons suppressed as private   : {self.__cohort__.get_suppressed_count()}')
        print(f'events suppressed as private    : {v_suppressed["events"]}')
        print(f'places suppressed as private    : {v_suppressed["places"]}')
        print(f'generations                     : {min(v_counts) if v_counts else "-"} .. {max(v_counts) if v_counts else "-"}')
        print('persons per generation          : ' + ', '.join(f'{v_generation}:{v_count}' for v_generation, v_count in v_counts.items()))

    def print_coverage(self, p_title: str = 'Coverage', p_fact_table=None) -> None:
        """
        Prints the coverage section on its own, so it can be shown again after the
        worksheet has been filled.

        :param p_title:
        :param p_fact_table: a rebuilt FactTable, or None to use the original
        :return: None
        """

        if p_fact_table is not None:
            self.__fact_table__ = p_fact_table

        self.__print_coverage_section__(p_title)

    def __print_coverage_section__(self, p_title: str = 'Coverage') -> None:
        v_rows = self.__fact_table__.get_rows()
        v_placed = self.__fact_table__.get_placed_rows()
        v_dated = [v_row for v_row in v_rows if v_row['date_precision'] != extract.c_precision_none]
        v_with_place = [v_row for v_row in v_rows if v_row['place_handle'] is not None]
        v_inherited = [v_row for v_row in v_placed if v_row['coord_inherited']]
        v_unverified = [v_row for v_row in v_placed if v_row['coord_provenance'] == geo.c_provenance_auto]
        v_first_year, v_last_year = self.__fact_table__.get_year_range()

        print('')
        print(f'=== {p_title} ===')
        print(f'facts collected                 : {len(v_rows)}')
        print(f'  with a usable date            : {len(v_dated)}')
        print(f'  with a place                  : {len(v_with_place)}')
        print(f'  animatable (date + coordinate): {len(v_placed)}'
              + (f' ({100.0 * len(v_placed) / len(v_dated):.0f}% of dated)' if len(v_dated) > 0 else ''))
        print(f'  coordinate inherited from a parent place : {len(v_inherited)}')
        print(f'  coordinate auto-filled, not yet verified : {len(v_unverified)}')
        print(f'time span                       : {v_first_year} .. {v_last_year}')

    def __print_suspect_date_section__(self) -> None:
        v_suspect = self.__fact_table__.get_suspect_rows()

        if len(v_suspect) == 0:
            return

        print('')
        print('=== Suspect dates (fix these in Gramps) ===')
        print('These are left out of the time span above; one mistyped year would otherwise')
        print('stretch the timeline and leave the camera zoomed out for the whole film.')
        print('')

        v_seen: set = set()
        for v_row, v_problems in v_suspect:
            if v_row['event_gramps_id'] in v_seen:
                continue
            v_seen.add(v_row['event_gramps_id'])

            print(f'{v_row["event_gramps_id"]:8} {v_row["event_type_name"][:12]:12} '
                  f'{v_row["date_start"]} .. {v_row["date_end"]}  {v_row["name"]}')
            for v_problem in v_problems:
                print(f'         - {v_problem}')

    def __print_gap_section__(self) -> None:
        v_unresolved = self.__place_index__.get_unresolved_handles(p_use_geocache=False)
        v_referenced = [v_handle for v_handle in v_unresolved if self.__all_events__.get(v_handle, 0) > 0]
        v_unlockable = sum(self.__dated_events__.get(v_handle, 0) for v_handle in v_referenced)

        v_types: dict = {}
        for v_handle in v_referenced:
            v_type = self.__place_index__.get_type_name(v_handle)
            v_types[v_type] = v_types.get(v_type, 0) + 1

        print('')
        print('=== Places Gramps cannot place ===')
        print(f'places with no coordinate in their chain : {len(v_unresolved)}')
        print(f'  of those, referenced by an event       : {len(v_referenced)}')
        print(f'  dated events they would unlock         : {v_unlockable}')
        print('  by type                                : ' + ', '.join(
            f'{v_type} {v_count}' for v_type, v_count in sorted(v_types.items(), key=lambda v_item: -v_item[1])))

        if len(v_referenced) == 0:
            return

        print('')
        print(f'{"id":8} {"dated":>5} {"all":>4} {"type":14} place')
        for v_handle in sorted(v_referenced, key=lambda v_h: -self.__dated_events__.get(v_h, 0))[:15]:
            v_place = self.__place_index__.get_place(v_handle)
            print(f'{v_place["gramps_id"]:8} '
                  f'{self.__dated_events__.get(v_handle, 0):5} '
                  f'{self.__all_events__.get(v_handle, 0):4} '
                  f'{self.__place_index__.get_type_name(v_handle)[:14]:14} '
                  f'{self.__place_index__.get_label(v_handle)}')
        if len(v_referenced) > 15:
            print(f'... and {len(v_referenced) - 15} more, all of them in the worksheet')

    #
    # Geocache worksheet
    #

    def write_geocache(self, p_path: str, p_geocoder=None, p_include_unreferenced: bool = False) -> dict:
        """
        Writes, or updates, the coordinate worksheet.

        Merges rather than overwrites: a row that was checked by hand, or whose
        coordinate no longer matches what the geocoder returned, is left exactly as it
        is. Without that, one re-run would throw away an afternoon of verification.

        :param p_path: where the worksheet lives
        :param p_geocoder: a PlaceGeocoder, or None to only re-list the gaps
        :param p_include_unreferenced: also list places that no event refers to
        :return: dict with counts, for the caller to report
        """

        v_existing = self.__read_existing_rows__(p_path)

        v_unresolved = self.__place_index__.get_unresolved_handles(p_use_geocache=False)
        if not p_include_unreferenced:
            v_unresolved = [v_handle for v_handle in v_unresolved if self.__all_events__.get(v_handle, 0) > 0]

        v_unresolved.sort(key=lambda v_handle: (-self.__dated_events__.get(v_handle, 0),
                                                -self.__all_events__.get(v_handle, 0),
                                                self.__place_index__.get_place(v_handle)['gramps_id']))

        v_statistics = {'total': len(v_unresolved), 'kept': 0, 'geocoded': 0,
                        'ok': 0, 'check': 0, 'inherits': 0, 'failed': 0, 'unlocked': 0}
        v_rows = []

        for v_index, v_handle in enumerate(v_unresolved, 1):
            v_place = self.__place_index__.get_place(v_handle)
            v_gramps_id = v_place['gramps_id']
            v_previous = v_existing.get(v_gramps_id)

            if (v_previous is not None) and self.__is_human_authored__(v_previous, p_geocoder):
                v_rows.append(self.__refresh_counts__(v_previous, v_handle))
                v_statistics['kept'] = v_statistics['kept'] + 1
                continue

            if p_geocoder is None:
                # No network: keep whatever the file already said, or list the gap
                v_rows.append(v_previous if v_previous is not None else self.__make_empty_row__(v_handle))
                continue

            logging.info(f'[{v_index}/{len(v_unresolved)}] geocoding {v_gramps_id}: {self.__place_index__.get_label(v_handle)}')
            v_result = p_geocoder.geocode(v_handle)
            v_statistics['geocoded'] = v_statistics['geocoded'] + 1

            v_row = self.__make_empty_row__(v_handle)
            v_row.update({
                'latitude': f'{v_result["latitude"]:.6f}' if v_result['latitude'] is not None else '',
                'longitude': f'{v_result["longitude"]:.6f}' if v_result['longitude'] is not None else '',
                'status': v_result['status'],
                'confidence': v_result['confidence'],
                'matched_name': v_result['matched_name'],
                'matched_kind': v_result['matched_kind'],
                'query_used': v_result['query_used'],
                'km_to_nearest_known': v_result['km_to_nearest_known'],
                'notes': v_result['notes'],
                'source': 'nominatim-auto',
                'checked': ''})
            v_rows.append(v_row)

            if v_result['status'] == geocoder_module.c_status_ok:
                v_statistics['ok'] = v_statistics['ok'] + 1
            elif v_result['status'] == geocoder_module.c_status_check:
                v_statistics['check'] = v_statistics['check'] + 1
            elif v_result['status'] == geocoder_module.c_status_inherits:
                v_statistics['inherits'] = v_statistics['inherits'] + 1
            else:
                v_statistics['failed'] = v_statistics['failed'] + 1

        v_statistics['unlocked'] = sum(int(v_row['dated_events'] or 0) for v_row in v_rows if v_row['latitude'])

        self.__write_rows__(p_path, v_rows)
        logging.info(f'Wrote {len(v_rows)} rows to {p_path}')

        return v_statistics

    def __read_existing_rows__(self, p_path: str) -> dict:
        """
        Reads the worksheet as it stands, keyed by Gramps ID.

        :param p_path:
        :return: dict
        """

        v_file = Path(p_path)
        if not v_file.exists():
            return {}

        with open(v_file, newline='', encoding='utf-8') as v_handle:
            v_lines = [v_line for v_line in v_handle if not v_line.startswith('#')]

        v_rows = {}
        for v_row in csv.DictReader(v_lines, delimiter=geo.c_geocache_delimiter):
            if v_row.get('gramps_id'):
                v_rows[v_row['gramps_id']] = {v_field: (v_row.get(v_field) or '') for v_field in geo.c_geocache_fields}

        return v_rows

    @staticmethod
    def __is_human_authored__(p_row: dict, p_geocoder) -> bool:
        """
        True when a row must not be touched.

        Three ways a row counts as human work: it is marked checked, its source says
        it did not come from the geocoder, or its coordinate differs from the one the
        geocoder still returns for the same query, which means it was corrected by hand.

        :param p_row:
        :param p_geocoder: a PlaceGeocoder, or None
        :return: bool
        """

        if (p_row.get('checked') or '').strip():
            return True

        if (p_row.get('source') or '').strip() not in {'', 'nominatim-auto'}:
            return True

        if p_geocoder is None:
            return False

        v_query = (p_row.get('query_used') or '').strip()
        v_latitude = geo.parse_coordinate(p_row.get('latitude'))
        v_longitude = geo.parse_coordinate(p_row.get('longitude'))

        if (len(v_query) == 0) or (v_latitude is None) or (v_longitude is None):
            return False

        v_candidates = p_geocoder.__geocoder__.search(v_query)
        if len(v_candidates) == 0:
            return True

        try:
            v_returned_latitude = float(v_candidates[0]['lat'])
            v_returned_longitude = float(v_candidates[0]['lon'])
        except (KeyError, TypeError, ValueError):
            return True

        # A hand correction moves the point; floating point round-tripping does not
        return geo.haversine_km(v_latitude, v_longitude, v_returned_latitude, v_returned_longitude) > 0.05

    def __make_empty_row__(self, p_place_handle: str) -> dict:
        """
        A worksheet row with everything known from Gramps and no coordinate.

        :param p_place_handle:
        :return: dict
        """

        v_place = self.__place_index__.get_place(p_place_handle)

        return {
            'gramps_id': v_place['gramps_id'],
            'place_name': v_place['name'],
            'place_type': self.__place_index__.get_type_name(p_place_handle),
            'full_label': self.__place_index__.get_label(p_place_handle),
            'dated_events': str(self.__dated_events__.get(p_place_handle, 0)),
            'all_events': str(self.__all_events__.get(p_place_handle, 0)),
            'latitude': '', 'longitude': '', 'status': '', 'confidence': '',
            'matched_name': '', 'matched_kind': '', 'query_used': '',
            'km_to_nearest_known': '', 'notes': '', 'source': '', 'checked': ''}

    def __refresh_counts__(self, p_row: dict, p_place_handle: str) -> dict:
        """
        Keeps a human-authored row but updates the event counts, which change as the
        tree grows and only affect the ordering.

        :param p_row:
        :param p_place_handle:
        :return: dict
        """

        v_row = dict(p_row)
        v_row['dated_events'] = str(self.__dated_events__.get(p_place_handle, 0))
        v_row['all_events'] = str(self.__all_events__.get(p_place_handle, 0))

        return v_row

    @staticmethod
    def __write_rows__(p_path: str, p_rows: list) -> None:
        """
        :param p_path:
        :param p_rows:
        :return: None
        """

        with open(p_path, 'w', newline='', encoding='utf-8') as v_file:
            for v_line in c_geocache_header_lines:
                v_file.write(v_line + '\n')

            v_writer = csv.DictWriter(v_file, fieldnames=geo.c_geocache_fields,
                                      delimiter=geo.c_geocache_delimiter, extrasaction='ignore')
            v_writer.writeheader()
            v_writer.writerows(p_rows)

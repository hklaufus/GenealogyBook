import csv
import json
import logging
import math
import re

from pathlib import Path

import gramps_db

# Coordinates that came from a place of one of these types describe a region, not a
# spot. They are usable, but must never be drawn as a pinpoint.
c_coarse_place_types: set[int] = {
    gramps_db.c_place_type_country,
    gramps_db.c_place_type_state,
    gramps_db.c_place_type_province,
    gramps_db.c_place_type_region,
    gramps_db.c_place_type_county,
    gramps_db.c_place_type_department,
    gramps_db.c_place_type_district}

# Rough radius, in km, of a place of a given type. Drives the size of the blob that
# an imprecise coordinate is drawn as.
c_place_type_radius_km: dict[int, float] = {
    gramps_db.c_place_type_country: 300.0,
    gramps_db.c_place_type_state: 120.0,
    gramps_db.c_place_type_province: 60.0,
    gramps_db.c_place_type_region: 60.0,
    gramps_db.c_place_type_county: 40.0,
    gramps_db.c_place_type_department: 40.0,
    gramps_db.c_place_type_district: 20.0,
    gramps_db.c_place_type_municipality: 8.0,
    gramps_db.c_place_type_city: 5.0,
    gramps_db.c_place_type_town: 3.0,
    gramps_db.c_place_type_village: 1.5,
    gramps_db.c_place_type_parish: 1.5,
    gramps_db.c_place_type_hamlet: 0.8,
    gramps_db.c_place_type_borough: 2.0,
    gramps_db.c_place_type_neighborhood: 1.0,
    gramps_db.c_place_type_locality: 1.0,
    gramps_db.c_place_type_farm: 0.3,
    gramps_db.c_place_type_street: 0.2,
    gramps_db.c_place_type_building: 0.1,
    gramps_db.c_place_type_number: 0.1}

c_default_radius_km: float = 10.0

# Provenance of a resolved coordinate, most trustworthy first
c_provenance_gramps: str = 'gramps'
c_provenance_inherited: str = 'gramps-inherited'
c_provenance_verified: str = 'geocache-verified'
c_provenance_auto: str = 'geocache-auto'

c_geocache_fields: list[str] = [
    'gramps_id', 'place_name', 'place_type', 'full_label',
    'dated_events', 'all_events', 'latitude', 'longitude',
    'status', 'confidence', 'matched_name', 'matched_kind',
    'query_used', 'km_to_nearest_known', 'notes', 'source', 'checked']

c_geocache_delimiter: str = ';'


def is_comment_line(p_line: str) -> bool:
    """
    True when a line of the worksheet is one of its header comments.

    The worksheet is meant to be opened in a spreadsheet, and saving it there rewrites
    every line with the full set of delimiters and quotes any line containing one. The
    comment that mentions the "checked" column comes back as

        "# Put your initials or a date in the ""checked"" column"; rows marked ...

    which no longer starts with a hash, so a naive filter lets it through as data and
    invents a row whose id is the comment. Looking past a leading quote costs nothing
    and keeps the file editable where it is meant to be edited.

    :param p_line:
    :return: bool
    """

    return p_line.lstrip('"\ufeff ').startswith('#')


def read_delimited_rows(p_path) -> list:
    """
    Reads the worksheet, skipping its header comments however they were saved.

    :param p_path:
    :return: list[dict]
    """

    with open(p_path, newline='', encoding='utf-8') as v_handle:
        v_lines = [v_line for v_line in v_handle if not is_comment_line(v_line)]

    return list(csv.DictReader(v_lines, delimiter=c_geocache_delimiter))


def parse_coordinate(p_value) -> float | None:
    """
    Converts a Gramps latitude or longitude into a float.

    Gramps stores these as free text. Decimal degrees are the normal case, but the
    user interface also accepts degrees/minutes/seconds, so both are handled.

    :param p_value: the raw string from the database
    :return: float, or None when the value is empty or unparsable
    """

    if p_value is None:
        return None

    if isinstance(p_value, (int, float)):
        return float(p_value)

    v_text = str(p_value).strip()
    if len(v_text) == 0:
        return None

    # Plain decimal degrees, optionally with a comma as decimal separator
    try:
        return float(v_text.replace(',', '.'))
    except ValueError:
        pass

    # Degrees / minutes / seconds, e.g. 52°5'30"N or N 52 05 30
    v_hemisphere = 1.0
    v_match = re.search(r'([NSEWnsewOoZz])', v_text)
    if v_match is not None:
        if v_match.group(1).upper() in {'S', 'W', 'Z'}:  # Zuid / West
            v_hemisphere = -1.0

    v_numbers = re.findall(r'\d+(?:[.,]\d+)?', v_text)
    if len(v_numbers) == 0:
        logging.warning(f'Cannot parse coordinate "{p_value}"')
        return None

    v_degrees = float(v_numbers[0].replace(',', '.'))
    v_minutes = float(v_numbers[1].replace(',', '.')) if len(v_numbers) > 1 else 0.0
    v_seconds = float(v_numbers[2].replace(',', '.')) if len(v_numbers) > 2 else 0.0

    return v_hemisphere * (v_degrees + v_minutes / 60.0 + v_seconds / 3600.0)


def haversine_km(p_latitude_1: float, p_longitude_1: float, p_latitude_2: float, p_longitude_2: float) -> float:
    """
    Great-circle distance between two points, in kilometres.

    :param p_latitude_1:
    :param p_longitude_1:
    :param p_latitude_2:
    :param p_longitude_2:
    :return: float
    """

    c_earth_radius_km = 6371.0

    v_delta_latitude = math.radians(p_latitude_2 - p_latitude_1)
    v_delta_longitude = math.radians(p_longitude_2 - p_longitude_1)

    v_a = (math.sin(v_delta_latitude / 2.0) ** 2
           + math.cos(math.radians(p_latitude_1)) * math.cos(math.radians(p_latitude_2))
           * math.sin(v_delta_longitude / 2.0) ** 2)

    return 2.0 * c_earth_radius_km * math.asin(math.sqrt(v_a))


class Coordinate:
    """A resolved position, together with how much it should be trusted."""

    __latitude__: float = None
    __longitude__: float = None
    __place_type__: int = None       # type of the place that supplied the coordinate
    __source_handle__: str = None    # which place supplied it
    __provenance__: str = None
    __inherited__: bool = False

    def __init__(self, p_latitude: float, p_longitude: float, p_place_type: int,
                 p_source_handle: str, p_provenance: str, p_inherited: bool = False):
        self.__latitude__ = p_latitude
        self.__longitude__ = p_longitude
        self.__place_type__ = p_place_type
        self.__source_handle__ = p_source_handle
        self.__provenance__ = p_provenance
        self.__inherited__ = p_inherited

    def get_radius_km(self) -> float:
        """
        How large the uncertainty around this coordinate is, in kilometres.

        :return: float
        """

        return c_place_type_radius_km.get(self.__place_type__, c_default_radius_km)

    def is_coarse(self) -> bool:
        """
        True when this coordinate describes a region rather than a spot.

        :return: bool
        """

        return self.__place_type__ in c_coarse_place_types

    def is_verified(self) -> bool:
        """
        True when the coordinate came from Gramps itself or from a geocache row that
        was checked by hand.

        :return: bool
        """

        return self.__provenance__ in {c_provenance_gramps, c_provenance_inherited, c_provenance_verified}


class PlaceIndex:
    """
    The whole place table, read once.

    place.Place issues a query per level of the enclosed_by chain and caches nothing,
    which is fine for the book but far too slow here: every event needs its chain
    resolved. This reads all places in a single query and answers from memory.
    """

    __places__: dict = None
    __handle_by_gramps_id__: dict = None
    __geocache__: dict = None
    __geocache_path__: str = None

    def __init__(self, p_cursor, p_geocache_path: str = None):
        self.__places__ = {}
        self.__handle_by_gramps_id__ = {}
        self.__geocache__ = {}
        self.__geocache_path__ = p_geocache_path

        p_cursor.execute('SELECT handle, enclosed_by, json_data FROM place')
        for v_handle, v_enclosed_by, v_json_data in p_cursor.fetchall():
            if v_json_data is None:
                continue

            v_place_data = json.loads(v_json_data)
            self.__places__[v_handle] = {
                'handle': v_handle,
                'enclosed_by': v_enclosed_by,
                'gramps_id': v_place_data['gramps_id'],
                'name': v_place_data['name']['value'],
                'latitude': parse_coordinate(v_place_data.get('lat')),
                'longitude': parse_coordinate(v_place_data.get('long')),
                'place_type': v_place_data['place_type'].get('value'),
                'place_type_string': v_place_data['place_type'].get('string'),
                'private': bool(v_place_data.get('private', False))}
            self.__handle_by_gramps_id__[v_place_data['gramps_id']] = v_handle

        if p_geocache_path is not None:
            self.read_geocache(p_geocache_path)

    def __len__(self) -> int:
        return len(self.__places__)

    def get_handles(self) -> list[str]:
        """
        All place handles.

        :return: list[str]
        """

        return list(self.__places__.keys())

    def get_place(self, p_place_handle: str) -> dict | None:
        """
        The raw record for a place.

        :param p_place_handle:
        :return: dict, or None when the handle is unknown
        """

        return self.__places__.get(p_place_handle)

    def get_handle_by_gramps_id(self, p_gramps_id: str) -> str | None:
        """
        :param p_gramps_id:
        :return: str, or None
        """

        return self.__handle_by_gramps_id__.get(p_gramps_id)

    def get_chain(self, p_place_handle: str) -> list[str]:
        """
        The place itself followed by its enclosing places, outwards.

        Guards against a cycle in enclosed_by, which would otherwise loop forever.

        :param p_place_handle:
        :return: list[str]
        """

        v_chain = []
        v_seen = set()
        v_handle = p_place_handle

        while (v_handle is not None) and (v_handle in self.__places__) and (v_handle not in v_seen):
            v_seen.add(v_handle)
            v_chain.append(v_handle)
            v_handle = self.__places__[v_handle]['enclosed_by']

        return v_chain

    def get_label(self, p_place_handle: str) -> str:
        """
        The full place name, from most to least specific, e.g.
        "Voorbeeldstraat 1, Amsterdam, Noord-Holland, Nederland".

        :param p_place_handle:
        :return: str
        """

        return ', '.join(self.__places__[v_handle]['name'] for v_handle in self.get_chain(p_place_handle))

    def get_type_name(self, p_place_handle: str) -> str:
        """
        The human-readable place type, preferring the custom string when Gramps has one.

        :param p_place_handle:
        :return: str
        """

        v_place = self.__places__.get(p_place_handle)
        if v_place is None:
            return 'Unknown'

        if v_place['place_type_string']:
            return v_place['place_type_string']

        return gramps_db.c_place_type_dict.get(v_place['place_type'], 'Unknown')

    def get_country_name(self, p_place_handle: str) -> str:
        """
        The name of the outermost place in the chain, which is the country in a
        well-formed Gramps hierarchy.

        :param p_place_handle:
        :return: str, empty when the place stands alone
        """

        v_chain = self.get_chain(p_place_handle)
        if len(v_chain) < 2:
            return ''

        return self.__places__[v_chain[-1]]['name']

    def resolve(self, p_place_handle: str, p_use_geocache: bool = True) -> Coordinate | None:
        """
        Finds a coordinate for a place: its own if it has one, otherwise the nearest
        enclosing place that does, otherwise a geocache row.

        :param p_place_handle:
        :param p_use_geocache: False to consider only what Gramps itself holds. The
            worksheet is built this way, so that a row stays listed until its
            coordinate has actually been transferred into Gramps - otherwise
            regenerating the worksheet would drop the very rows awaiting verification.
        :return: Coordinate, or None when nothing in the chain has a coordinate
        """

        v_chain = self.get_chain(p_place_handle)

        for v_index, v_handle in enumerate(v_chain):
            v_place = self.__places__[v_handle]

            if (v_place['latitude'] is not None) and (v_place['longitude'] is not None):
                return Coordinate(
                    p_latitude=v_place['latitude'],
                    p_longitude=v_place['longitude'],
                    p_place_type=v_place['place_type'],
                    p_source_handle=v_handle,
                    p_provenance=c_provenance_gramps if v_index == 0 else c_provenance_inherited,
                    p_inherited=v_index > 0)

            if not p_use_geocache:
                continue

            v_cached = self.__geocache__.get(v_place['gramps_id'])
            if v_cached is not None:
                return Coordinate(
                    p_latitude=v_cached['latitude'],
                    p_longitude=v_cached['longitude'],
                    p_place_type=v_place['place_type'],
                    p_source_handle=v_handle,
                    p_provenance=c_provenance_verified if v_cached['checked'] else c_provenance_auto,
                    p_inherited=v_index > 0)

        return None

    def is_private(self, p_place_handle: str) -> bool:
        """
        True when the place itself, or any place enclosing it, is flagged private in
        Gramps.

        :param p_place_handle:
        :return: bool
        """

        return any(self.__places__[v_handle]['private'] for v_handle in self.get_chain(p_place_handle))

    def get_known_coordinates(self) -> list[tuple]:
        """
        Every place that carries a coordinate in Gramps itself, for use as a
        plausibility reference when geocoding.

        :return: list of (latitude, longitude, name)
        """

        return [(v_place['latitude'], v_place['longitude'], v_place['name'])
                for v_place in self.__places__.values()
                if (v_place['latitude'] is not None) and (v_place['longitude'] is not None)]

    def get_unresolved_handles(self, p_use_geocache: bool = True) -> list[str]:
        """
        Places for which resolve() finds nothing at all.

        :param p_use_geocache: False to list the places Gramps itself cannot place,
            which is what the worksheet is for
        :return: list[str]
        """

        return [v_handle for v_handle in self.__places__
                if self.resolve(v_handle, p_use_geocache=p_use_geocache) is None]

    #
    # Geocache
    #

    def read_geocache(self, p_path: str) -> int:
        """
        Reads the auto-filled coordinate worksheet, if it exists.

        Rows without usable coordinates are skipped rather than treated as absent
        data, so a FAILED row does not shadow a coordinate inherited from a parent.

        :param p_path:
        :return: int, the number of rows loaded
        """

        v_file = Path(p_path)
        if not v_file.exists():
            return 0

        self.__geocache__ = {}

        for v_row in read_delimited_rows(v_file):
            if not (v_row.get('gramps_id') or '').strip():
                continue

            v_latitude = parse_coordinate(v_row.get('latitude'))
            v_longitude = parse_coordinate(v_row.get('longitude'))
            if (v_latitude is None) or (v_longitude is None):
                continue

            self.__geocache__[v_row['gramps_id']] = {
                'latitude': v_latitude,
                'longitude': v_longitude,
                'checked': bool((v_row.get('checked') or '').strip()),
                'row': v_row}

        logging.info(f'Read {len(self.__geocache__)} coordinates from {p_path}')

        return len(self.__geocache__)

    def drop_unverified_geocache(self) -> int:
        """
        Forgets every auto-filled coordinate that has not been checked by hand.

        Used by --strict-coords, for when the film is final and a plausible guess is
        no longer good enough.

        :return: int, the number of coordinates dropped
        """

        v_unverified = [v_gramps_id for v_gramps_id, v_entry in self.__geocache__.items() if not v_entry['checked']]

        for v_gramps_id in v_unverified:
            del self.__geocache__[v_gramps_id]

        return len(v_unverified)

    def get_geocache_row(self, p_gramps_id: str) -> dict | None:
        """
        The raw worksheet row for a place, as read from disk.

        :param p_gramps_id:
        :return: dict, or None
        """

        v_cached = self.__geocache__.get(p_gramps_id)
        if v_cached is None:
            return None

        return v_cached['row']

    def is_geocache_checked(self, p_gramps_id: str) -> bool:
        """
        True when the worksheet row for this place has been verified by hand.

        :param p_gramps_id:
        :return: bool
        """

        v_cached = self.__geocache__.get(p_gramps_id)

        return (v_cached is not None) and v_cached['checked']

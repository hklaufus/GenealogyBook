import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from pathlib import Path

import gramps_db

from . import geo

c_nominatim_url: str = 'https://nominatim.openstreetmap.org/search'

# The Nominatim usage policy asks for at most one request per second and a
# User-Agent that identifies the application.
c_request_delay_seconds: float = 1.1
c_user_agent: str = 'GenealogyChart/1.0 (personal genealogy project; https://github.com/hklaufus/GenealogyBook)'
c_request_timeout_seconds: int = 30
c_candidate_limit: int = 3

c_status_ok: str = 'OK'
c_status_check: str = 'CHECK'
c_status_failed: str = 'FAILED'
c_status_inherits: str = 'INHERITS'

# A place of one of these types is a spot inside a settlement. Geocoders rarely know
# a parish house or a farm by name, and they do not need to: the place inherits its
# position from the village that encloses it, so the village is the row worth fixing.
c_inheriting_place_types: set = {
    gramps_db.c_place_type_building,
    gramps_db.c_place_type_number,
    gramps_db.c_place_type_farm}

# Gramps records a cemetery as a custom type, so it carries no enum value to match on
# and has to be recognised by name. It belongs with the types above: a cemetery is a
# spot inside a settlement, it inherits its position from that settlement, and asking a
# geocoder for one by name is both unnecessary and a good way to get a confident wrong
# answer. Compared lowercased against the custom type string.
c_inheriting_place_type_names: set = {
    'cemetery', 'begraafplaats', 'kerkhof', 'churchyard', 'graveyard'}

# Distance beyond which a result is suspicious, given that this tree is concentrated
# in north-west Europe
c_distance_warning_km: float = 200.0

# Small villages legitimately score low, so only a very weak match is worth a flag
c_low_importance: float = 0.15

# A second candidate only competes when it is somewhere else entirely, rather than a
# church or a street within the same village, and is about as strong a match
c_candidate_distance_km: float = 25.0
c_candidate_importance_ratio: float = 0.7

# The database names countries in Dutch; Nominatim answers in whatever language it
# has. Only a mismatch that survives this table is worth flagging.
c_country_aliases: dict = {
    'nederland': {'nederland', 'netherlands', 'the netherlands', 'holland'},
    'deutschland': {'deutschland', 'germany', 'duitsland'},
    'belgium': {'belgium', 'belgië', 'belgie', 'belgique', 'belgien'},
    'belgië': {'belgium', 'belgië', 'belgie', 'belgique', 'belgien'},
    'belgie': {'belgium', 'belgië', 'belgie', 'belgique', 'belgien'},
    'oostenrijk': {'oostenrijk', 'austria', 'österreich', 'osterreich'},
    'frankrijk': {'frankrijk', 'france', 'frankreich'},
    'france': {'frankrijk', 'france', 'frankreich'},
    'polen': {'polen', 'poland', 'polska'},
    'poland': {'polen', 'poland', 'polska'},
    'zwitserland': {'zwitserland', 'switzerland', 'schweiz', 'suisse'},
    'indonesië': {'indonesië', 'indonesie', 'indonesia', 'nederlands-indië'},
    'verenigd koninkrijk': {'verenigd koninkrijk', 'united kingdom', 'great britain'},
    'united states of america': {'united states of america', 'united states',
                                 'verenigde staten van amerika', 'verenigde staten'},
    'canada': {'canada'},
    'australië': {'australië', 'australie', 'australia'}}


class NominatimGeocoder:
    """
    A small, polite Nominatim client.

    Responses are cached on disk, so re-running the report re-queries nothing and the
    service is hit once per distinct query, ever.
    """

    __cache_path__: str = None
    __cache__: dict = None
    __request_count__: int = 0
    __last_request_time__: float = 0.0

    def __init__(self, p_cache_path: str):
        self.__cache_path__ = p_cache_path
        self.__cache__ = {}
        self.__request_count__ = 0
        self.__last_request_time__ = 0.0

        v_file = Path(p_cache_path)
        if v_file.exists():
            try:
                with open(v_file, encoding='utf-8') as v_handle:
                    self.__cache__ = json.load(v_handle)
                logging.info(f'Read {len(self.__cache__)} cached geocoder responses from {p_cache_path}')
            except (OSError, ValueError) as v_error:
                logging.warning(f'Cannot read geocoder cache "{p_cache_path}": {v_error}')

    def __save_cache__(self) -> None:
        """
        :return: None
        """

        try:
            with open(self.__cache_path__, 'w', encoding='utf-8') as v_handle:
                json.dump(self.__cache__, v_handle)
        except OSError as v_error:
            logging.warning(f'Cannot write geocoder cache "{self.__cache_path__}": {v_error}')

    def search(self, p_query: str) -> list:
        """
        Looks a query up, from the cache when possible.

        :param p_query:
        :return: list of Nominatim result dicts, empty when nothing was found
        """

        if p_query in self.__cache__:
            return self.__cache__[p_query]

        v_elapsed = time.monotonic() - self.__last_request_time__
        if v_elapsed < c_request_delay_seconds:
            time.sleep(c_request_delay_seconds - v_elapsed)

        v_url = c_nominatim_url + '?' + urllib.parse.urlencode({
            'q': p_query,
            'format': 'jsonv2',
            'limit': c_candidate_limit,
            'addressdetails': 1,
            'accept-language': 'nl,en'})

        v_results = []
        try:
            v_request = urllib.request.Request(v_url, headers={'User-Agent': c_user_agent})
            with urllib.request.urlopen(v_request, timeout=c_request_timeout_seconds) as v_response:
                v_results = json.load(v_response)
        except (urllib.error.URLError, TimeoutError, ValueError) as v_error:
            logging.warning(f'Geocoder request failed for "{p_query}": {v_error}')
            return []

        self.__last_request_time__ = time.monotonic()
        self.__request_count__ = self.__request_count__ + 1

        self.__cache__[p_query] = v_results
        self.__save_cache__()

        return v_results

    def get_request_count(self) -> int:
        """
        How many requests actually went out, as opposed to being served from cache.

        :return: int
        """

        return self.__request_count__


class PlaceGeocoder:
    """
    Finds a coordinate for a Gramps place and says how much to trust it.

    Nothing here is authoritative: every answer is written to a worksheet for the user to
    check by hand before it goes into Gramps. The point of the plausibility checks is
    to order that work and to catch the confident wrong answers, which are the real
    risk with historical place names.
    """

    __geocoder__ = None
    __place_index__ = None
    __known_coordinates__: list = None

    def __init__(self, p_geocoder: NominatimGeocoder, p_place_index):
        self.__geocoder__ = p_geocoder
        self.__place_index__ = p_place_index
        self.__known_coordinates__ = p_place_index.get_known_coordinates()

    def get_queries(self, p_place_handle: str) -> list:
        """
        The query ladder for a place: the full hierarchy first, then progressively less
        of it.

        Dropping levels is what makes vanished parents such as "Preußen" findable, but
        a match at a later rung is weaker evidence, so which rung succeeded is recorded.

        :param p_place_handle:
        :return: list[str]
        """

        v_names = [self.__place_index__.get_place(v_handle)['name']
                   for v_handle in self.__place_index__.get_chain(p_place_handle)]
        v_names = [v_name for v_name in v_names if len(v_name.strip()) > 0]

        if len(v_names) == 0:
            return []

        v_queries = [', '.join(v_names)]

        if len(v_names) > 2:
            v_queries.append(', '.join([v_names[0], v_names[-1]]))

        if len(v_names) > 1:
            v_queries.append(v_names[0])

        v_unique = []
        for v_query in v_queries:
            if v_query not in v_unique:
                v_unique.append(v_query)

        return v_unique

    def geocode(self, p_place_handle: str) -> dict:
        """
        Geocodes one place and runs the plausibility checks.

        :param p_place_handle:
        :return: dict with the coordinate, a status and the evidence behind it
        """

        v_place = self.__place_index__.get_place(p_place_handle)
        v_label = self.__place_index__.get_label(p_place_handle)
        v_type_name = self.__place_index__.get_type_name(p_place_handle)

        v_chain = self.__place_index__.get_chain(p_place_handle)
        v_parent_name = self.__place_index__.get_place(v_chain[1])['name'] if len(v_chain) > 1 else ''

        v_result = {
            'latitude': None,
            'longitude': None,
            'status': c_status_failed,
            'confidence': '',
            'matched_name': '',
            'matched_kind': '',
            'query_used': '',
            'km_to_nearest_known': '',
            'notes': 'nothing found and nothing to inherit from; place this one by hand'}

        # A building or a farm takes its position from the settlement around it. Asking
        # a geocoder for it by name wastes a request and turns a non-problem into a
        # failure; fixing the parent fixes this place too.
        v_inherits_by_type = (v_place['place_type'] in c_inheriting_place_types
                              or v_type_name.strip().lower() in c_inheriting_place_type_names)

        if v_inherits_by_type and (len(v_parent_name) > 0):
            v_result['status'] = c_status_inherits
            v_result['notes'] = (f'a {v_type_name.lower()} takes its position from "{v_parent_name}"; '
                                 f'no separate coordinate is needed')
            return v_result

        v_hit = None
        v_rung = 0
        v_candidates = []
        v_query_used = ''

        for v_rung, v_query in enumerate(self.get_queries(p_place_handle)):
            v_candidates = self.__geocoder__.search(v_query)
            if len(v_candidates) > 0:
                v_hit = v_candidates[0]
                v_query_used = v_query
                break

        if v_hit is None:
            # Nothing found, but an enclosing place can still supply a coordinate once
            # it has one. That is a weaker position, not a dead end.
            if len(v_parent_name) > 0:
                v_result['status'] = c_status_inherits
                v_result['notes'] = (f'not found by name; it will inherit from "{v_parent_name}" '
                                     f'once that has a coordinate')
            return v_result

        try:
            v_latitude = float(v_hit['lat'])
            v_longitude = float(v_hit['lon'])
        except (KeyError, TypeError, ValueError):
            return v_result

        v_notes = []

        # 1. Does the country Nominatim returned match the Gramps hierarchy?
        v_expected_country = self.__place_index__.get_country_name(p_place_handle).strip().lower()
        v_returned_country = (v_hit.get('address', {}).get('country') or '').strip()
        if (len(v_expected_country) > 0) and (len(v_returned_country) > 0):
            v_accepted = c_country_aliases.get(v_expected_country, {v_expected_country})
            if v_returned_country.lower() not in v_accepted:
                v_notes.append(f'country mismatch: Gramps says "{v_expected_country}", OSM says "{v_returned_country}"')

        # 2. How far is this from the nearest place whose coordinate came from Gramps?
        v_nearest_km, v_nearest_name = self.__find_nearest_known__(v_latitude, v_longitude)
        if (v_nearest_km is not None) and (v_nearest_km > c_distance_warning_km):
            v_notes.append(f'{v_nearest_km:.0f} km from the nearest known place ({v_nearest_name})')

        # 3. Did it take a reduced query? Then a parent has vanished or been renamed.
        if v_rung > 0:
            v_notes.append(f'matched only on the reduced query "{v_query_used}"')

        # 4. A region cannot be a pinpoint.
        if v_place['place_type'] in geo.c_coarse_place_types:
            v_notes.append(f'{v_type_name}-level: this is a centroid, not a location')

        v_importance = v_hit.get('importance')
        if isinstance(v_importance, (int, float)):
            v_result['confidence'] = f'{v_importance:.3f}'

        # 5. Is there a genuinely competing candidate? Nominatim routinely returns the
        #    village, its church and a street in it, which is one place described three
        #    ways and no cause for concern. A candidate somewhere else entirely, of
        #    comparable strength, is a real ambiguity.
        v_competitor = self.__find_competitor__(v_latitude, v_longitude, v_importance, v_candidates)
        if v_competitor is not None:
            v_notes.append(f'competing candidate {v_competitor[0]:.0f} km away: "{v_competitor[1]}"')

        # 6. A weak match in OSM's own terms. Hamlets score low legitimately, so the
        #    threshold is set where the score stops meaning anything.
        if isinstance(v_importance, (int, float)) and (v_importance < c_low_importance):
            v_notes.append(f'very low OSM importance ({v_importance:.2f})')

        v_result.update({
            'latitude': v_latitude,
            'longitude': v_longitude,
            'status': c_status_ok if len(v_notes) == 0 else c_status_check,
            'matched_name': v_hit.get('display_name', ''),
            'matched_kind': f'{v_hit.get("category", "")}/{v_hit.get("type", "")}',
            'query_used': v_query_used,
            'km_to_nearest_known': f'{v_nearest_km:.1f}' if v_nearest_km is not None else '',
            'notes': '; '.join(v_notes)})

        logging.debug(f'Geocoded "{v_label}" -> {v_latitude:.5f}, {v_longitude:.5f} [{v_result["status"]}]')

        return v_result

    @staticmethod
    def __find_competitor__(p_latitude: float, p_longitude: float, p_importance, p_candidates: list):
        """
        The first runner-up that describes a different place rather than a detail of
        the same one.

        :param p_latitude: latitude of the chosen candidate
        :param p_longitude: longitude of the chosen candidate
        :param p_importance: OSM importance of the chosen candidate
        :param p_candidates: the whole candidate list, best first
        :return: (km, display name), or None when nothing competes
        """

        for v_candidate in p_candidates[1:]:
            try:
                v_latitude = float(v_candidate['lat'])
                v_longitude = float(v_candidate['lon'])
            except (KeyError, TypeError, ValueError):
                continue

            v_separation = geo.haversine_km(p_latitude, p_longitude, v_latitude, v_longitude)
            if v_separation < c_candidate_distance_km:
                continue

            v_candidate_importance = v_candidate.get('importance')
            if (isinstance(p_importance, (int, float))
                    and isinstance(v_candidate_importance, (int, float))
                    and (v_candidate_importance < p_importance * c_candidate_importance_ratio)):
                continue

            return v_separation, v_candidate.get('display_name', '')

        return None

    def __find_nearest_known__(self, p_latitude: float, p_longitude: float) -> tuple:
        """
        Distance to the closest place whose coordinate came from Gramps itself.

        :param p_latitude:
        :param p_longitude:
        :return: (km, name), or (None, '') when the database has no coordinates at all
        """

        v_nearest_km = None
        v_nearest_name = ''

        for v_latitude, v_longitude, v_name in self.__known_coordinates__:
            v_distance = geo.haversine_km(p_latitude, p_longitude, v_latitude, v_longitude)
            if (v_nearest_km is None) or (v_distance < v_nearest_km):
                v_nearest_km = v_distance
                v_nearest_name = v_name

        return v_nearest_km, v_nearest_name

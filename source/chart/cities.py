import csv
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request

from pathlib import Path

# Towns that were already established and locally significant well before this film
# begins in 1570, and that still exist, so drawing them is true for the whole span
# rather than only for its recent end.
#
# They are deliberately drawn as uniform markers with no size and no population
# figure. The dataset that would support "how big was this city in 1650" - Reba,
# Reitsma and Seto's historical urban populations - sits behind a registration this
# project cannot complete, and the open alternatives are no good: the
# historical-basemaps places file is archaeological sites with no populations, and
# Wikidata holds only thirteen population records before 1850 across four cities.
# Rather than size these by present-day population, which would put twentieth-century
# conurbations on a seventeenth-century map, they are orientation landmarks only.
#
# Each entry is a display name and the names to look for in Natural Earth, which is
# where the coordinates come from - none of them are typed in here.
c_established_cities: list[tuple] = [
    ('Amsterdam', ('Amsterdam',)),
    ('Rotterdam', ('Rotterdam',)),
    ('Den Haag', ('The Hague', 'Den Haag', "'s-Gravenhage")),
    ('Utrecht', ('Utrecht',)),
    ('Leiden', ('Leiden',)),
    ('Haarlem', ('Haarlem',)),
    ('Delft', ('Delft',)),
    ('Dordrecht', ('Dordrecht',)),
    ('Groningen', ('Groningen',)),
    ('Leeuwarden', ('Leeuwarden',)),
    ('Zwolle', ('Zwolle',)),
    ('Deventer', ('Deventer',)),
    ('Nijmegen', ('Nijmegen',)),
    ('Arnhem', ('Arnhem',)),
    ("'s-Hertogenbosch", ("'s-Hertogenbosch", 'Den Bosch')),
    ('Maastricht', ('Maastricht',)),
    ('Middelburg', ('Middelburg',)),
    ('Alkmaar', ('Alkmaar',)),
    ('Antwerpen', ('Antwerp', 'Antwerpen')),
    ('Brussel', ('Brussels', 'Bruxelles', 'Brussel')),
    ('Gent', ('Ghent', 'Gent')),
    ('Brugge', ('Bruges', 'Brugge')),
    ('Leuven', ('Leuven', 'Louvain')),
    ('Luik', ('Liege', 'Liège', 'Luik')),
    ('Mechelen', ('Mechelen', 'Malines')),
    ('Keulen', ('Cologne', 'Koln', 'Köln')),
    ('Aken', ('Aachen', 'Aix-la-Chapelle')),
    ('Duisburg', ('Duisburg',)),
    ('Dusseldorf', ('Dusseldorf', 'Düsseldorf')),
    ('Munster', ('Munster', 'Münster')),
    ('Osnabruck', ('Osnabruck', 'Osnabrück')),
    ('Bremen', ('Bremen',)),
    ('Hamburg', ('Hamburg',)),
    ('Hannover', ('Hannover', 'Hanover')),
    ('Braunschweig', ('Braunschweig', 'Brunswick')),
    ('Magdeburg', ('Magdeburg',)),
    ('Frankfurt', ('Frankfurt', 'Frankfurt am Main')),
    ('Mainz', ('Mainz',)),
    ('Trier', ('Trier',)),
    ('Koblenz', ('Koblenz', 'Coblenz')),
    ('Kassel', ('Kassel', 'Cassel')),
    ('Berlin', ('Berlin',)),
    ('Leipzig', ('Leipzig',)),
    ('Nurnberg', ('Nuremberg', 'Nurnberg', 'Nürnberg')),
    ('Augsburg', ('Augsburg',)),
    ('Munchen', ('Munich', 'Munchen', 'München')),
    ('Straatsburg', ('Strasbourg',)),
    ('Metz', ('Metz',)),
    ('Rijsel', ('Lille',)),
    ('Parijs', ('Paris',)),
    ('Rouen', ('Rouen',)),
    ('Reims', ('Reims',)),
    ('Londen', ('London',)),
    ('Norwich', ('Norwich',)),
    ('York', ('York',)),
    ('Bazel', ('Basel', 'Basle')),
    ('Bern', ('Bern', 'Berne')),
    ('Zurich', ('Zurich', 'Zürich')),
    ('Geneve', ('Geneva', 'Genève')),
    ('Wenen', ('Vienna', 'Wien')),
    ('Praag', ('Prague', 'Praha')),
    ('Krakau', ('Krakow', 'Kraków', 'Cracow')),
    ('Gdansk', ('Gdansk', 'Gdańsk', 'Danzig')),
    ('Kopenhagen', ('Copenhagen', 'Kobenhavn', 'København'))]

c_cache_name: str = 'cities.csv'

# Natural Earth's populated places is a sparse global selection - 7342 places for the
# whole world - and it simply does not carry towns the size of Nijmegen or Leiden,
# which are useful landmarks at this scale. Whatever it cannot supply is
# looked up in Wikidata instead, so every coordinate still comes from a source.
c_wikidata_endpoint: str = 'https://query.wikidata.org/sparql'
c_wikidata_agent: str = 'GenealogyChart/1.0 (personal genealogy project)'
c_wikidata_countries: str = 'wd:Q55 wd:Q31 wd:Q183 wd:Q142 wd:Q145 wd:Q39 wd:Q40 wd:Q36 wd:Q35'


class CityIndex:
    """
    The orientation landmarks drawn under the family.

    Coordinates come from Natural Earth rather than from anyone's memory, resolved once
    by name and then cached, so the file in the cache is reproducible from the list
    above rather than being a pile of hand-typed numbers.
    """

    __cities__: list = None
    __cache_path__: Path = None

    def __init__(self, p_cache_path: str):
        self.__cache_path__ = Path(p_cache_path).joinpath(c_cache_name)
        self.__cities__ = []

        if self.__cache_path__.exists():
            self.__read_cache__()
        else:
            self.__resolve__()

    def __read_cache__(self) -> None:
        """
        :return: None
        """

        try:
            with open(self.__cache_path__, newline='', encoding='utf-8') as v_file:
                self.__cities__ = [{'name': v_row['name'],
                                    'latitude': float(v_row['latitude']),
                                    'longitude': float(v_row['longitude'])}
                                   for v_row in csv.DictReader(v_file)]
            logging.info(f'Read {len(self.__cities__)} landmark cities from {self.__cache_path__}')
        except (OSError, ValueError, KeyError) as v_error:
            logging.warning(f'Cannot read "{self.__cache_path__}": {v_error}')
            self.__cities__ = []

    def __resolve__(self) -> None:
        """
        Looks every city up in Natural Earth and caches what was found.

        :return: None
        """

        try:
            import cartopy.io.shapereader as shapereader
        except ImportError as v_error:
            logging.warning(f'Cannot load Natural Earth places: {v_error}')
            return

        try:
            v_path = shapereader.natural_earth(resolution='10m', category='cultural',
                                               name='populated_places')
            v_reader = shapereader.Reader(v_path)
        except Exception as v_error:
            logging.warning(f'Cannot read Natural Earth populated places: {v_error}')
            return

        v_by_name: dict = {}
        for v_record in v_reader.records():
            for v_field in ('NAME', 'NAMEASCII', 'NAME_EN', 'NAMEALT'):
                v_value = v_record.attributes.get(v_field)
                if v_value:
                    v_by_name.setdefault(str(v_value).strip().lower(), v_record)

        v_missing = []
        for v_display, v_aliases in c_established_cities:
            v_record = None
            for v_alias in v_aliases:
                v_record = v_by_name.get(v_alias.strip().lower())
                if v_record is not None:
                    break

            if v_record is None:
                v_missing.append(v_display)
                continue

            self.__cities__.append({
                'name': v_display,
                'latitude': float(v_record.geometry.y),
                'longitude': float(v_record.geometry.x)})

        if len(v_missing) > 0:
            v_found = self.__resolve_from_wikidata__(v_missing)
            for v_display, v_aliases in c_established_cities:
                if v_display not in v_found:
                    continue
                self.__cities__.append({'name': v_display,
                                        'latitude': v_found[v_display][0],
                                        'longitude': v_found[v_display][1]})
            v_missing = [v_name for v_name in v_missing if v_name not in v_found]

        logging.info(f'Resolved {len(self.__cities__)} of {len(c_established_cities)} landmark cities'
                     + (f'; not found: {", ".join(v_missing)}' if len(v_missing) > 0 else ''))

        self.__write_cache__()

    @staticmethod
    def __resolve_from_wikidata__(p_missing: list) -> dict:
        """
        Looks up whatever Natural Earth did not have.

        :param p_missing: display names still unresolved
        :return: dict display name -> (latitude, longitude)
        """

        v_wanted: dict = {}
        for v_display, v_aliases in c_established_cities:
            if v_display in p_missing:
                for v_alias in v_aliases:
                    v_wanted[v_alias] = v_display

        if len(v_wanted) == 0:
            return {}

        v_values = ' '.join(f'"{v_alias}"' for v_alias in v_wanted)
        v_query = ('SELECT ?name ?coord WHERE { '
                   f'VALUES ?name {{ {v_values} }} '
                   '?city rdfs:label ?label ; wdt:P31 wd:Q515 ; wdt:P625 ?coord ; wdt:P17 ?country . '
                   f'VALUES ?country {{ {c_wikidata_countries} }} '
                   'FILTER(STR(?label) = ?name) }')

        v_url = c_wikidata_endpoint + '?' + urllib.parse.urlencode({'query': v_query, 'format': 'json'})

        try:
            v_request = urllib.request.Request(v_url, headers={'User-Agent': c_wikidata_agent})
            with urllib.request.urlopen(v_request, timeout=120) as v_response:
                v_data = json.load(v_response)
        except (urllib.error.URLError, TimeoutError, ValueError) as v_error:
            logging.warning(f'Wikidata lookup failed: {v_error}')
            return {}

        v_found: dict = {}
        for v_binding in v_data.get('results', {}).get('bindings', []):
            v_name = v_binding['name']['value']
            v_match = re.match(r'Point\(([-\d.]+) ([-\d.]+)\)', v_binding['coord']['value'])
            if (v_match is None) or (v_name not in v_wanted):
                continue
            # A city carries the same label in several languages, so the first wins
            v_found.setdefault(v_wanted[v_name], (float(v_match.group(2)), float(v_match.group(1))))

        logging.info(f'Wikidata supplied {len(v_found)} coordinates Natural Earth lacked')

        return v_found

    def __write_cache__(self) -> None:
        """
        :return: None
        """

        try:
            with open(self.__cache_path__, 'w', newline='', encoding='utf-8') as v_file:
                v_writer = csv.DictWriter(v_file, fieldnames=['name', 'latitude', 'longitude'])
                v_writer.writeheader()
                v_writer.writerows(self.__cities__)
        except OSError as v_error:
            logging.warning(f'Cannot write "{self.__cache_path__}": {v_error}')

    def __len__(self) -> int:
        return len(self.__cities__)

    def get_visible(self, p_extent: list, p_limit: int = 0) -> list:
        """
        The landmarks inside a view, nearest the middle first.

        :param p_extent: [west, east, south, north]
        :param p_limit: at most this many, or 0 for all
        :return: list[dict]
        """

        v_centre_x = (p_extent[0] + p_extent[1]) / 2.0
        v_centre_y = (p_extent[2] + p_extent[3]) / 2.0

        v_visible = [v_city for v_city in self.__cities__
                     if (p_extent[0] <= v_city['longitude'] <= p_extent[1])
                     and (p_extent[2] <= v_city['latitude'] <= p_extent[3])]

        v_visible.sort(key=lambda v_city: (abs(v_city['longitude'] - v_centre_x)
                                           + abs(v_city['latitude'] - v_centre_y)))

        if p_limit > 0:
            return v_visible[:p_limit]

        return v_visible

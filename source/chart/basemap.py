import json
import logging
import pickle
import urllib.error
import urllib.request

from pathlib import Path

import shapely
import shapely.geometry

# Snapshots published by https://github.com/aourednik/historical-basemaps, restricted
# to the ones that matter for a tree that starts in the sixteenth century. The gap
# between 1715 and 1783 is the widest in the range.
c_era_years: list[int] = [
    1500, 1530, 1600, 1650, 1700, 1715, 1783, 1800, 1815, 1878, 1880,
    1900, 1914, 1920, 1930, 1938, 1945, 1960, 1994, 2000, 2010]

c_source_url_template: str = ('https://raw.githubusercontent.com/aourednik/historical-basemaps'
                              '/master/geojson/world_{year}.geojson')

c_attribution_lines: list[str] = [
    'Historical boundaries in this directory come from:',
    '  https://github.com/aourednik/historical-basemaps',
    '  Licensed GPL-3.0. Attribute it wherever these maps are shown.',
    '',
    'The authors state the collection is work in progress and ask that the maps be',
    'verified against other sources before academic use. National boundaries only',
    'become meaningful in Europe after the Peace of Westphalia (1648), and earlier',
    'borders are approximate. BORDERPRECISION in the data records how certain each',
    'border is; the chart draws less certain borders more faintly.']

c_attribution_file: str = 'ATTRIBUTION.txt'

# Douglas-Peucker tolerance in degrees. Kept fine: measured on the 1715 snapshot, the
# whole dataset is only about sixty vertices per polity, so the angular look of these
# borders is the source data rather than the simplification, and throwing more of it
# away buys nothing. At this tolerance simplification is nearly a no-op and costs
# 0.03 s per era.
c_simplify_tolerance: float = 0.001

# Corner-rounding passes over each ring. These outlines were digitised coarsely and
# read as faceted polygons at map scale. Rounding them is also the more honest
# rendering: a border the dataset itself marks as approximate should not be drawn with
# sharp surveyed-looking corners.
c_smoothing_passes: int = 2

# Border certainty, as the dataset records it: 1 approximate .. 3 settled in law
# Weights kept low: over a coloured terrain these read far heavier than they did over
# a flat fill, and a border the dataset marks as approximate should not be the boldest
# thing on the map.
c_precision_styles: dict = {
    1: {'linewidth': 0.45, 'alpha': 0.30, 'dashes': (3, 3)},
    2: {'linewidth': 0.55, 'alpha': 0.42, 'dashes': (6, 3)},
    3: {'linewidth': 0.65, 'alpha': 0.52, 'dashes': None}}

c_default_precision: int = 2
c_border_colour: str = '#6b5644'
c_halo_width_multiplier: float = 2.2
c_halo_alpha_multiplier: float = 0.18

# These outlines were drawn for global and continental maps. Zoomed in far enough,
# they visibly disagree with the coastline - and a national border means little at the
# scale of a village anyway - so they fade out rather than assert a precision the data
# does not have.
c_fade_full_degrees: float = 6.0   # at or above this width, borders draw at full strength
c_fade_out_degrees: float = 1.0    # at or below this width, borders are gone
c_fade_floor: float = 0.0


def smooth_ring(p_coordinates: list, p_passes: int = c_smoothing_passes) -> list:
    """
    Chaikin corner-cutting on a closed ring.

    Each pass replaces every corner with two points a quarter and three quarters along
    its edges, which rounds the angle without moving the line far. Two passes are
    enough to take the facets off a coarse outline; more starts shrinking small shapes.

    :param p_coordinates: the ring, first point repeated at the end
    :param p_passes:
    :return: list of (x, y)
    """

    v_points = list(p_coordinates)
    if len(v_points) < 4:
        return v_points

    if v_points[0] == v_points[-1]:
        v_points = v_points[:-1]

    for _ in range(p_passes):
        if len(v_points) < 4:
            break

        v_next = []
        for v_index in range(len(v_points)):
            v_a = v_points[v_index]
            v_b = v_points[(v_index + 1) % len(v_points)]
            v_next.append((0.75 * v_a[0] + 0.25 * v_b[0], 0.75 * v_a[1] + 0.25 * v_b[1]))
            v_next.append((0.25 * v_a[0] + 0.75 * v_b[0], 0.25 * v_a[1] + 0.75 * v_b[1]))
        v_points = v_next

    return v_points + [v_points[0]]


def smooth_geometry(p_geometry, p_passes: int = c_smoothing_passes):
    """
    Rounds the corners of a polygon or multipolygon.

    :param p_geometry: a shapely geometry
    :param p_passes:
    :return: a shapely geometry
    """

    if p_passes <= 0:
        return p_geometry

    v_polygons = p_geometry.geoms if hasattr(p_geometry, 'geoms') else [p_geometry]
    v_smoothed = []

    for v_polygon in v_polygons:
        if not hasattr(v_polygon, 'exterior'):
            continue

        try:
            v_exterior = smooth_ring(list(v_polygon.exterior.coords), p_passes)
            v_interiors = [smooth_ring(list(v_ring.coords), p_passes)
                           for v_ring in v_polygon.interiors]
            v_new = shapely.geometry.Polygon(v_exterior, v_interiors)
            if not v_new.is_valid:
                v_new = v_new.buffer(0)
            if not v_new.is_empty:
                v_smoothed.append(v_new)
        except (ValueError, shapely.errors.GEOSException):
            v_smoothed.append(v_polygon)

    if len(v_smoothed) == 0:
        return p_geometry

    if len(v_smoothed) == 1:
        return v_smoothed[0]

    return shapely.geometry.MultiPolygon([v_geometry for v_geometry in v_smoothed
                                          if v_geometry.geom_type == 'Polygon'])


def get_era_year(p_year: int) -> int:
    """
    The era snapshot that applies to a given year.

    Returns the nearest *preceding* snapshot, and the snapshot is then held constant
    until the next one. Interpolating between two snapshots would invent borders that
    never existed, so the chart never does it.

    :param p_year:
    :return: int, one of c_era_years
    """

    v_applicable = [v_era for v_era in c_era_years if v_era <= p_year]

    if len(v_applicable) == 0:
        return c_era_years[0]

    return max(v_applicable)


def get_era_label(p_year: int, p_language: str = 'en') -> str:
    """
    What to print on the frame, so the map never claims more than it knows.

    :param p_year:
    :param p_language:
    :return: str
    """

    v_era = get_era_year(p_year)

    if p_language == 'nl':
        return f'grenzen van {v_era}'

    return f'borders as of {v_era}'


def get_zoom_fade(p_extent: list = None) -> float:
    """
    How strongly to draw borders at a given zoom, between 0 and 1.

    :param p_extent: [west, east, south, north], or None for the whole world
    :return: float
    """

    if p_extent is None:
        return 1.0

    v_width = abs(p_extent[1] - p_extent[0])

    if v_width >= c_fade_full_degrees:
        return 1.0

    if v_width <= c_fade_out_degrees:
        return c_fade_floor

    v_span = c_fade_full_degrees - c_fade_out_degrees

    return c_fade_floor + (1.0 - c_fade_floor) * (v_width - c_fade_out_degrees) / v_span


class Polity:
    """One political entity in one era."""

    __name__: str = None
    __subject_to__: str = None
    __precision__: int = None
    __geometry__ = None

    def __init__(self, p_name: str, p_subject_to: str, p_precision: int, p_geometry):
        self.__name__ = p_name
        self.__subject_to__ = p_subject_to
        self.__precision__ = p_precision
        self.__geometry__ = p_geometry


class EraLibrary:
    """
    The historical border snapshots: fetched once, simplified once, cached on disk.

    Parsing 1.5 MB of GeoJSON and simplifying several hundred multipolygons takes long
    enough that doing it per frame would dominate the render. Each era is therefore
    reduced to a list of simplified geometries and cached as WKB, which loads in a
    fraction of the time.
    """

    __cache_path__: Path = None
    __allow_download__: bool = True
    __tolerance__: float = c_simplify_tolerance
    __eras__: dict = None

    def __init__(self, p_cache_path: str, p_allow_download: bool = True,
                 p_tolerance: float = c_simplify_tolerance):
        self.__cache_path__ = Path(p_cache_path)
        self.__allow_download__ = p_allow_download
        self.__tolerance__ = p_tolerance
        self.__eras__ = {}

        self.__cache_path__.mkdir(parents=True, exist_ok=True)

        v_attribution = self.__cache_path__.joinpath(c_attribution_file)
        if not v_attribution.exists():
            v_attribution.write_text('\n'.join(c_attribution_lines) + '\n', encoding='utf-8')

    def __get_geojson_path__(self, p_era_year: int) -> Path | None:
        """
        The GeoJSON for an era, downloading it once if it is not cached yet.

        :param p_era_year:
        :return: Path, or None when it is absent and cannot be fetched
        """

        v_path = self.__cache_path__.joinpath(f'world_{p_era_year}.geojson')

        if v_path.exists():
            return v_path

        if not self.__allow_download__:
            logging.warning(f'Era {p_era_year} is not cached and downloading is disabled')
            return None

        v_url = c_source_url_template.format(year=p_era_year)
        logging.info(f'Downloading borders for {p_era_year} from {v_url}')

        try:
            with urllib.request.urlopen(v_url, timeout=60) as v_response:
                v_data = v_response.read()
        except (urllib.error.URLError, TimeoutError) as v_error:
            logging.warning(f'Cannot download era {p_era_year}: {v_error}')
            return None

        v_path.write_bytes(v_data)

        return v_path

    def __get_cache_path__(self, p_era_year: int) -> Path:
        """
        Where the simplified geometries for an era live.

        The tolerance is part of the name, so changing it does not silently reuse
        geometry simplified for a different one.

        :param p_era_year:
        :return: Path
        """

        return self.__cache_path__.joinpath(f'world_{p_era_year}_simplified_{self.__tolerance__:g}.pickle')

    def load_era(self, p_era_year: int) -> list:
        """
        The polities of one era, simplified and ready to draw.

        :param p_era_year:
        :return: list[Polity], empty when the era could not be obtained
        """

        if p_era_year in self.__eras__:
            return self.__eras__[p_era_year]

        v_cache_file = self.__get_cache_path__(p_era_year)

        if v_cache_file.exists():
            try:
                with open(v_cache_file, 'rb') as v_handle:
                    v_records = pickle.load(v_handle)
                self.__eras__[p_era_year] = [
                    Polity(v_name, v_subject_to, v_precision, shapely.from_wkb(v_wkb))
                    for v_name, v_subject_to, v_precision, v_wkb in v_records]
                return self.__eras__[p_era_year]
            except (OSError, ValueError, pickle.UnpicklingError) as v_error:
                logging.warning(f'Ignoring unreadable border cache "{v_cache_file}": {v_error}')

        v_polities = self.__parse_era__(p_era_year)
        self.__eras__[p_era_year] = v_polities

        if len(v_polities) > 0:
            try:
                with open(v_cache_file, 'wb') as v_handle:
                    pickle.dump([(v_polity.__name__, v_polity.__subject_to__, v_polity.__precision__,
                                  shapely.to_wkb(v_polity.__geometry__)) for v_polity in v_polities], v_handle)
            except OSError as v_error:
                logging.warning(f'Cannot write border cache "{v_cache_file}": {v_error}')

        return v_polities

    def __parse_era__(self, p_era_year: int) -> list:
        """
        Reads and simplifies one era's GeoJSON.

        :param p_era_year:
        :return: list[Polity]
        """

        v_path = self.__get_geojson_path__(p_era_year)
        if v_path is None:
            return []

        try:
            with open(v_path, encoding='utf-8') as v_handle:
                v_data = json.load(v_handle)
        except (OSError, ValueError) as v_error:
            logging.warning(f'Cannot read "{v_path}": {v_error}')
            return []

        v_polities = []
        v_skipped = 0

        for v_feature in v_data.get('features', []):
            v_geometry_data = v_feature.get('geometry')
            if v_geometry_data is None:
                continue

            try:
                v_geometry = shapely.geometry.shape(v_geometry_data)
            except (AttributeError, KeyError, TypeError, ValueError):
                v_skipped = v_skipped + 1
                continue

            if v_geometry.is_empty:
                continue

            # Historical outlines are not always valid rings; repairing beats dropping
            if not v_geometry.is_valid:
                v_geometry = v_geometry.buffer(0)
                if v_geometry.is_empty:
                    v_skipped = v_skipped + 1
                    continue

            v_geometry = v_geometry.simplify(self.__tolerance__, preserve_topology=True)
            if v_geometry.is_empty:
                continue

            v_geometry = smooth_geometry(v_geometry)
            if v_geometry.is_empty:
                continue

            v_properties = v_feature.get('properties', {})
            v_precision = v_properties.get('BORDERPRECISION')
            if not isinstance(v_precision, int) or (v_precision not in c_precision_styles):
                v_precision = c_default_precision

            v_polities.append(Polity(
                p_name=v_properties.get('NAME'),
                p_subject_to=v_properties.get('SUBJECTO'),
                p_precision=v_precision,
                p_geometry=v_geometry))

        logging.info(f'Era {p_era_year}: {len(v_polities)} polities'
                     + (f', {v_skipped} unusable geometries skipped' if v_skipped > 0 else ''))

        return v_polities

    def prefetch(self, p_years: list) -> list:
        """
        Makes sure every era covering the given years is downloaded and simplified.

        :param p_years:
        :return: list[int], the era years now available
        """

        v_eras = sorted({get_era_year(v_year) for v_year in p_years})

        for v_era in v_eras:
            self.load_era(v_era)

        return v_eras

    #
    # Drawing
    #

    def draw_borders(self, p_axes, p_year: int, p_extent: list = None,
                     p_colour: str = c_border_colour) -> int:
        """
        Draws the borders of the era that applies to a year.

        Each border is drawn twice: a wide, very faint halo underneath a thin line.
        That reads as a soft edge rather than a hard one, which is the honest way to
        show boundaries this uncertain, and it needs no image filtering.

        :param p_axes: a cartopy GeoAxes
        :param p_year:
        :param p_extent: [west, east, south, north] to clip to, or None for everything
        :param p_colour:
        :return: int, the era year drawn, or 0 when nothing was available
        """

        import cartopy.crs as ccrs

        v_era = get_era_year(p_year)
        v_polities = self.load_era(v_era)

        if len(v_polities) == 0:
            return 0

        v_fade = get_zoom_fade(p_extent)
        if v_fade <= 0.0:
            return v_era

        v_visible = self.__select_visible__(v_polities, p_extent)

        for v_precision, v_style in c_precision_styles.items():
            v_geometries = [v_polity.__geometry__ for v_polity in v_visible
                            if v_polity.__precision__ == v_precision]
            if len(v_geometries) == 0:
                continue

            p_axes.add_geometries(
                v_geometries, crs=ccrs.PlateCarree(),
                facecolor='none', edgecolor=p_colour,
                linewidth=v_style['linewidth'] * c_halo_width_multiplier,
                alpha=v_style['alpha'] * c_halo_alpha_multiplier * v_fade,
                zorder=3)

            v_collection = p_axes.add_geometries(
                v_geometries, crs=ccrs.PlateCarree(),
                facecolor='none', edgecolor=p_colour,
                linewidth=v_style['linewidth'], alpha=v_style['alpha'] * v_fade,
                zorder=3)

            if v_style['dashes'] is not None:
                v_collection.set_linestyle([(0, v_style['dashes'])])

        return v_era

    @staticmethod
    def __select_visible__(p_polities: list, p_extent: list = None) -> list:
        """
        The polities that overlap the drawn extent.

        Drawing the whole world when the camera is over one province is the single easiest
        way to make every frame slow.

        :param p_polities:
        :param p_extent: [west, east, south, north], or None
        :return: list[Polity]
        """

        if p_extent is None:
            return p_polities

        v_box = shapely.geometry.box(p_extent[0], p_extent[2], p_extent[1], p_extent[3])

        return [v_polity for v_polity in p_polities if v_polity.__geometry__.intersects(v_box)]

    def get_visible_polities(self, p_year: int, p_extent: list, p_limit: int = 6) -> list:
        """
        The largest polities in view, for labelling a still.

        :param p_year:
        :param p_extent: [west, east, south, north]
        :param p_limit:
        :return: list of (name, representative point) pairs
        """

        v_polities = self.load_era(get_era_year(p_year))
        v_box = shapely.geometry.box(p_extent[0], p_extent[2], p_extent[1], p_extent[3])

        v_candidates = []
        for v_polity in v_polities:
            if v_polity.__name__ is None:
                continue

            try:
                v_clipped = v_polity.__geometry__.intersection(v_box)
            except shapely.errors.GEOSException:
                continue

            if v_clipped.is_empty:
                continue

            v_candidates.append((v_clipped.area, v_polity.__name__, v_clipped.representative_point()))

        v_candidates.sort(key=lambda v_item: -v_item[0])

        v_seen: set = set()
        v_labels = []
        for v_area, v_name, v_point in v_candidates:
            if v_name in v_seen:
                continue
            v_seen.add(v_name)
            v_labels.append((v_name, v_point))
            if len(v_labels) >= p_limit:
                break

        return v_labels


# A pyramid of extent widths in degrees, each half the one above. A camera position is
# snapped to one of these and to a grid of that size, so panning and small zoom changes
# keep reusing the same cached image instead of provoking a fresh render.
c_raster_levels: list[float] = [360.0, 180.0, 90.0, 45.0, 22.5, 11.25, 5.625, 2.8125, 1.40625, 0.703125]

# Height of a tile as a fraction of its width, in degrees. Near this tree's latitudes a
# tile of this shape is roughly square once projected.
c_tile_aspect: float = 0.6

# How much larger than the requested view a tile is, so the camera can pan inside one
c_tile_margin: float = 1.6

c_maximum_latitude: float = 85.0
c_raster_size_pixels: int = 2600
c_raster_land: str = '#f6f3ee'
c_raster_ocean: str = '#dfe9f3'
c_raster_lake: str = '#dfe9f3'
c_raster_river: str = '#b9cbdd'
c_raster_coast: str = '#8d99a4'


def snap_extent(p_extent: list) -> tuple:
    """
    Rounds a view out to the nearest cached tile.

    Rendering a fresh basemap for every camera position would cost as much as drawing
    cartopy per frame, which is exactly what the raster cache exists to avoid. Snapping
    means a slow pan across a province reuses one image.

    :param p_extent: [west, east, south, north] the camera wants to show
    :return: (level width in degrees, snapped [west, east, south, north])
    """

    v_wanted = abs(p_extent[1] - p_extent[0]) * c_tile_margin

    v_level = c_raster_levels[-1]
    for v_candidate in sorted(c_raster_levels):
        if v_candidate >= v_wanted:
            v_level = v_candidate
            break
    else:
        v_level = max(c_raster_levels)

    # Mercator cannot show the poles, and at the widest levels the nominal tile height
    # would run past them, so the height is capped before anything is aligned to it
    v_height = min(v_level * c_tile_aspect, 2.0 * c_maximum_latitude)
    v_step_x = v_level / 2.0
    v_step_y = v_height / 2.0

    v_centre_x = (p_extent[0] + p_extent[1]) / 2.0
    v_centre_y = (p_extent[2] + p_extent[3]) / 2.0

    v_west = round((v_centre_x - v_level / 2.0) / v_step_x) * v_step_x
    v_south = round((v_centre_y - v_height / 2.0) / v_step_y) * v_step_y

    v_west = max(min(v_west, 180.0 - v_level), -180.0)
    v_south = max(min(v_south, c_maximum_latitude - v_height), -c_maximum_latitude)

    return v_level, [v_west, v_west + v_level, v_south, v_south + v_height]


class RasterCache:
    """
    Pre-rendered basemap images, one per era and tile.

    Cartopy reprojects and redraws its features whenever the axes extent changes, so
    animating on a live GeoAxes pays that cost on every frame, and blitting cannot help
    because the extent is the thing that changes. Rendering each era-and-tile once to a
    PNG and then panning over it on ordinary axes moves that cost out of the loop
    entirely.
    """

    __era_library__ = None
    __cache_path__: Path = None
    __size_pixels__: int = c_raster_size_pixels
    __terrain__ = None
    __draw_borders__: bool = False

    def __init__(self, p_era_library, p_cache_path: str = None, p_size_pixels: int = c_raster_size_pixels,
                 p_terrain=None, p_draw_borders: bool = False):
        self.__era_library__ = p_era_library
        self.__size_pixels__ = p_size_pixels
        self.__terrain__ = p_terrain
        self.__draw_borders__ = p_draw_borders

        if p_cache_path is None:
            self.__cache_path__ = p_era_library.__cache_path__.joinpath('rasters')
        else:
            self.__cache_path__ = Path(p_cache_path)

        self.__cache_path__.mkdir(parents=True, exist_ok=True)

    def is_drawing_borders(self) -> bool:
        """
        :return: bool
        """

        return self.__draw_borders__

    def get(self, p_year: int, p_extent: list) -> tuple:
        """
        The basemap image covering a view, rendering it first if it is not cached.

        :param p_year: the year whose era applies
        :param p_extent: [west, east, south, north] the camera wants to show
        :return: (path to the PNG, the snapped extent it covers, the era drawn)
        """

        v_era = get_era_year(p_year)
        v_level, v_snapped = snap_extent(p_extent)

        v_style = self.__terrain__.__name__ if (self.__terrain__ is not None
                                                and self.__terrain__.is_available()) else 'flat'
        if not self.__draw_borders__:
            # Without borders nothing in the tile depends on the era, so one tile serves
            # the whole film at that place and scale
            v_era = 0

        v_name = (f'era{v_era}_lvl{v_level:g}'
                  f'_w{v_snapped[0]:.4f}_s{v_snapped[2]:.4f}_{self.__size_pixels__}_{v_style}'
                  f'{"_b" if self.__draw_borders__ else ""}.png')
        v_path = self.__cache_path__.joinpath(v_name)

        if not v_path.exists():
            self.__render__(v_era, v_snapped, v_path)

        return v_path, v_snapped, v_era

    def __render__(self, p_era_year: int, p_extent: list, p_path: Path) -> None:
        """
        Draws one tile to a PNG with no axes, margins or decoration, so the image maps
        exactly onto its geographic extent.

        :param p_era_year:
        :param p_extent:
        :param p_path:
        :return: None
        """

        import cartopy.crs as ccrs
        import cartopy.feature as cfeature
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt

        v_scale = '10m' if abs(p_extent[1] - p_extent[0]) <= 45.0 else '50m'

        v_width_inches = 10.0
        v_height_inches = v_width_inches * c_tile_aspect
        v_dots_per_inch = self.__size_pixels__ / v_width_inches

        v_figure = plt.figure(figsize=(v_width_inches, v_height_inches), dpi=v_dots_per_inch)
        v_axes = v_figure.add_axes([0.0, 0.0, 1.0, 1.0], projection=ccrs.PlateCarree())
        v_axes.set_extent(p_extent, crs=ccrs.PlateCarree())
        v_axes.set_axis_off()

        v_terrain = self.__terrain__.get_crop(p_extent) if self.__terrain__ is not None else None

        if v_terrain is not None:
            # Terrain carries the colour: land tinted by cover and elevation, water by
            # depth, with shaded relief. It is soft at this scale, which is why every
            # edge the eye reads is drawn as vector on top of it rather than relied on
            # from the image.
            v_axes.imshow(v_terrain, origin='upper', extent=p_extent,
                          transform=ccrs.PlateCarree(), alpha=c_terrain_alpha,
                          interpolation='bilinear', zorder=0)
        else:
            v_axes.add_feature(cfeature.OCEAN.with_scale(v_scale), facecolor=c_raster_ocean)
            v_axes.add_feature(cfeature.LAND.with_scale(v_scale), facecolor=c_raster_land)
            v_axes.add_feature(cfeature.LAKES.with_scale(v_scale), facecolor=c_raster_lake, alpha=0.8)

        v_axes.add_feature(cfeature.RIVERS.with_scale(v_scale), edgecolor=c_raster_river, linewidth=0.5)
        v_axes.coastlines(resolution=v_scale, color=c_raster_coast, linewidth=0.6)

        if self.__draw_borders__:
            self.__era_library__.draw_borders(v_axes, p_era_year, p_extent=p_extent)

        v_figure.savefig(p_path, dpi=v_dots_per_inch, pad_inches=0.0)
        plt.close(v_figure)

        logging.info(f'Rendered basemap tile {p_path.name}')


# Natural Earth's cartographic terrain rasters: land tinted by cover and elevation,
# water by depth, with shaded relief. This is the look the NASA Blue Marble image
# suggests, but drawn for maps rather than photographed, so it stays legible under the
# lines and labels the chart puts on top.
#
# The 50m sheet is the default. Neither sheet is sharp at the scale this film usually
# sits at - 30 px per degree against a frame that wants about 160 - so the terrain is
# a soft wash of colour underneath, and every edge the eye actually reads (coastline,
# rivers, borders) is drawn as vector on top of it.
c_terrain_sources: dict = {
    '50m': {'url': 'https://naturalearth.s3.amazonaws.com/50m_raster/NE1_50M_SR_W.zip',
            'member': 'NE1_50M_SR_W.tif', 'pixels_per_degree': 30},
    '10m': {'url': 'https://naturalearth.s3.amazonaws.com/10m_raster/NE1_HR_LC_SR_W_DR.zip',
            'member': 'NE1_HR_LC_SR_W_DR.tif', 'pixels_per_degree': 60}}

c_default_terrain: str = '50m'

# How much paler the terrain is drawn, so the marks stay dominant
c_terrain_alpha: float = 0.72


class TerrainImage:
    """
    The coloured terrain sheet the basemap tiles are painted with.

    Downloaded once, unpacked once, then held in memory and cropped per tile. It is a
    plate carree image of the whole world, so cropping is arithmetic on pixel indices
    rather than a reprojection.
    """

    __path__: Path = None
    __array__ = None
    __name__: str = None

    def __init__(self, p_cache_path: str, p_name: str = c_default_terrain,
                 p_allow_download: bool = True):
        self.__name__ = p_name if p_name in c_terrain_sources else c_default_terrain

        v_source = c_terrain_sources[self.__name__]
        v_directory = Path(p_cache_path)
        v_directory.mkdir(parents=True, exist_ok=True)

        self.__path__ = v_directory.joinpath(v_source['member'])

        if not self.__path__.exists():
            if not p_allow_download:
                logging.warning(f'Terrain sheet {self.__name__} is not cached and downloading is disabled')
                return
            self.__download__(v_source, v_directory)

    def __download__(self, p_source: dict, p_directory: Path) -> None:
        """
        Fetches and unpacks the terrain sheet.

        :param p_source:
        :param p_directory:
        :return: None
        """

        import zipfile

        v_zip_path = p_directory.joinpath(Path(p_source['url']).name)

        if not v_zip_path.exists():
            logging.info(f'Downloading the {self.__name__} terrain sheet - this happens once')
            try:
                with urllib.request.urlopen(p_source['url'], timeout=600) as v_response:
                    v_zip_path.write_bytes(v_response.read())
            except (urllib.error.URLError, TimeoutError) as v_error:
                logging.warning(f'Cannot download the terrain sheet: {v_error}')
                return

        try:
            with zipfile.ZipFile(v_zip_path) as v_archive:
                for v_member in v_archive.namelist():
                    if v_member.endswith(p_source['member']):
                        self.__path__.write_bytes(v_archive.read(v_member))
                        break
        except (OSError, zipfile.BadZipFile) as v_error:
            logging.warning(f'Cannot unpack the terrain sheet: {v_error}')
            return

        v_zip_path.unlink(missing_ok=True)
        logging.info(f'Terrain sheet ready: {self.__path__}')

    def is_available(self) -> bool:
        """
        :return: bool
        """

        return (self.__path__ is not None) and self.__path__.exists()

    def __load__(self):
        """
        :return: the whole sheet as a numpy array, or None
        """

        if self.__array__ is not None:
            return self.__array__

        if not self.is_available():
            return None

        try:
            import numpy
            from PIL import Image

            Image.MAX_IMAGE_PIXELS = None
            with Image.open(self.__path__) as v_image:
                self.__array__ = numpy.asarray(v_image.convert('RGB'))
            logging.info(f'Terrain sheet loaded: {self.__array__.shape[1]}x{self.__array__.shape[0]}')
        except Exception as v_error:
            logging.warning(f'Cannot read the terrain sheet: {v_error}')
            return None

        return self.__array__

    def get_crop(self, p_extent: list):
        """
        The part of the sheet covering a geographic extent.

        :param p_extent: [west, east, south, north]
        :return: numpy array, or None when the sheet is unavailable
        """

        v_array = self.__load__()
        if v_array is None:
            return None

        v_height, v_width = v_array.shape[0], v_array.shape[1]

        v_left = int((p_extent[0] + 180.0) / 360.0 * v_width)
        v_right = int((p_extent[1] + 180.0) / 360.0 * v_width)
        v_top = int((90.0 - p_extent[3]) / 180.0 * v_height)
        v_bottom = int((90.0 - p_extent[2]) / 180.0 * v_height)

        v_left = max(0, min(v_width - 2, v_left))
        v_right = max(v_left + 1, min(v_width, v_right))
        v_top = max(0, min(v_height - 2, v_top))
        v_bottom = max(v_top + 1, min(v_height, v_bottom))

        return v_array[v_top:v_bottom, v_left:v_right]

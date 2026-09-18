import logging

from pathlib import Path

import matplotlib
matplotlib.use('Agg')  # no display is available when this runs from a terminal

import cartopy.crs as ccrs
import cartopy.feature as cfeature
import matplotlib.pyplot as plt
import numpy

from . import extract
from . import geo

# A still would usually be empty on an exact year, so gather what happened around it
c_window_years: int = 2

# Percentile clip for the frame, so one emigrant does not pull the view out to a
# world map. The real camera smooths this over time; a still does not need to.
c_clip_percentile: float = 5.0
c_padding_fraction: float = 0.25
c_minimum_extent_degrees: float = 0.5

c_figure_size_inches: tuple = (12.0, 7.5)
c_figure_dots_per_inch: int = 110

c_label_limit: int = 8
c_polity_label_limit: int = 6

c_category_colours: dict = {
    extract.c_category_vital: '#1f6feb',
    extract.c_category_family: '#bf3989',
    extract.c_category_education: '#1a7f5a',
    extract.c_category_profession: '#9a6700',
    extract.c_category_residence: '#57606a',
    extract.c_category_other: '#8b949e'}


def select_rows(p_fact_table, p_year: int, p_window: int = c_window_years) -> list:
    """
    The placeable facts within a few years of the given year.

    :param p_fact_table: FactTable
    :param p_year:
    :param p_window: how many years either side to include
    :return: list[dict]
    """

    v_selected = []

    for v_row in p_fact_table.get_placed_rows():
        if len(extract.get_date_problems(v_row)) > 0:
            continue

        v_year = v_row['date_start'].year
        if abs(v_year - p_year) <= p_window:
            v_selected.append(v_row)

    return v_selected


def compute_extent(p_rows: list, p_aspect: float = None) -> list:
    """
    A map extent that holds the given points, ignoring the outermost few percent.

    The extent is widened to the figure's aspect ratio. Without that, cartopy keeps
    the projection square and shrinks the axes to whatever shape the data happens to
    have, which leaves a narrow strip of map in a wide empty figure.

    :param p_rows:
    :param p_aspect: width / height of the figure; defaults to the module setting
    :return: [west, east, south, north] in degrees
    """

    if p_aspect is None:
        p_aspect = c_figure_size_inches[0] / c_figure_size_inches[1]

    v_longitudes = numpy.array([v_row['longitude'] for v_row in p_rows], dtype=float)
    v_latitudes = numpy.array([v_row['latitude'] for v_row in p_rows], dtype=float)

    v_west = float(numpy.percentile(v_longitudes, c_clip_percentile))
    v_east = float(numpy.percentile(v_longitudes, 100.0 - c_clip_percentile))
    v_south = float(numpy.percentile(v_latitudes, c_clip_percentile))
    v_north = float(numpy.percentile(v_latitudes, 100.0 - c_clip_percentile))

    v_centre_longitude = (v_west + v_east) / 2.0
    v_centre_latitude = (v_south + v_north) / 2.0

    v_width = max((v_east - v_west) * (1.0 + c_padding_fraction), c_minimum_extent_degrees)
    v_height = max((v_north - v_south) * (1.0 + c_padding_fraction), c_minimum_extent_degrees)

    # A degree of longitude is shorter than a degree of latitude away from the equator,
    # so compare them in projected terms before matching the figure shape
    v_convergence = max(numpy.cos(numpy.radians(v_centre_latitude)), 0.05)
    v_projected_aspect = (v_width * v_convergence) / v_height

    if v_projected_aspect < p_aspect:
        v_width = p_aspect * v_height / v_convergence
    else:
        v_height = v_width * v_convergence / p_aspect

    return [v_centre_longitude - v_width / 2.0, v_centre_longitude + v_width / 2.0,
            max(v_centre_latitude - v_height / 2.0, -85.0), min(v_centre_latitude + v_height / 2.0, 85.0)]


def is_inside(p_row: dict, p_extent: list) -> bool:
    """
    True when a point falls inside the drawn extent.

    :param p_row:
    :param p_extent: [west, east, south, north]
    :return: bool
    """

    return ((p_extent[0] <= p_row['longitude'] <= p_extent[1])
            and (p_extent[2] <= p_row['latitude'] <= p_extent[3]))


def render_still(p_year: int, p_fact_table, p_cohort, p_output_path: str,
                 p_era_library=None, p_window: int = c_window_years) -> str | None:
    """
    Draws one diagnostic frame.

    This is not the film: no camera smoothing, no balloons, no motion. It exists to
    answer two questions early - do the places and dates land where they should, and
    do the period borders line up with them?

    :param p_year:
    :param p_fact_table: FactTable
    :param p_cohort: Cohort
    :param p_output_path:
    :param p_era_library: an EraLibrary for period borders, or None for none
    :param p_window:
    :return: the file written, or None when there was nothing to draw
    """

    v_rows = select_rows(p_fact_table, p_year, p_window)

    if len(v_rows) == 0:
        logging.warning(f'{p_year}: nothing placeable within {p_window} years, no frame written')
        return None

    v_extent = compute_extent(v_rows)

    v_figure = plt.figure(figsize=c_figure_size_inches, dpi=c_figure_dots_per_inch)
    v_axes = v_figure.add_subplot(1, 1, 1, projection=ccrs.Mercator())
    v_axes.set_extent(v_extent, crs=ccrs.PlateCarree())

    v_axes.add_feature(cfeature.OCEAN.with_scale('10m'), facecolor='#dfe9f3')
    v_axes.add_feature(cfeature.LAND.with_scale('10m'), facecolor='#f6f3ee')
    v_axes.add_feature(cfeature.LAKES.with_scale('10m'), facecolor='#dfe9f3', alpha=0.8)
    v_axes.add_feature(cfeature.RIVERS.with_scale('10m'), edgecolor='#b9cbdd', linewidth=0.4)
    v_axes.coastlines(resolution='10m', color='#8d99a4', linewidth=0.5)

    # Period borders rather than today's. Held at the nearest preceding snapshot, never
    # interpolated, and labelled on the frame so the map does not overclaim.
    v_era = 0
    if p_era_library is not None:
        v_era = p_era_library.draw_borders(v_axes, p_year, p_extent=v_extent)

        for v_name, v_point in p_era_library.get_visible_polities(p_year, v_extent, p_limit=c_polity_label_limit):
            v_axes.annotate(
                v_name.upper(),
                xy=(v_point.x, v_point.y),
                xycoords=ccrs.PlateCarree()._as_mpl_transform(v_axes),
                fontsize=7, color='#8a7867', alpha=0.9,
                ha='center', va='center', annotation_clip=True, zorder=3)

    # Imprecise coordinates first, as soft blobs underneath the precise points, so the
    # map never implies more accuracy than the data has
    for v_row in v_rows:
        if v_row['coord_radius_km'] is None or v_row['coord_radius_km'] < 3.0:
            continue

        v_axes.scatter(
            v_row['longitude'], v_row['latitude'],
            s=float(v_row['coord_radius_km']) * 6.0,
            color=c_category_colours.get(v_row['event_category'], '#8b949e'),
            alpha=0.10, linewidths=0, transform=ccrs.PlateCarree(), zorder=2)

    for v_category, v_colour in c_category_colours.items():
        v_category_rows = [v_row for v_row in v_rows if v_row['event_category'] == v_category]
        if len(v_category_rows) == 0:
            continue

        v_unverified = [v_row for v_row in v_category_rows if v_row['coord_provenance'] == geo.c_provenance_auto]
        v_verified = [v_row for v_row in v_category_rows if v_row['coord_provenance'] != geo.c_provenance_auto]

        # The legend must name every category present, whether or not any of its
        # points happen to be verified
        v_label = f'{v_category} ({len(v_category_rows)})'

        if len(v_verified) > 0:
            v_axes.scatter([v_row['longitude'] for v_row in v_verified],
                           [v_row['latitude'] for v_row in v_verified],
                           s=34, color=v_colour, edgecolors='white', linewidths=0.6,
                           label=v_label, transform=ccrs.PlateCarree(), zorder=4)
            v_label = None

        # An unverified coordinate is drawn hollow: visible, but never mistaken for fact
        if len(v_unverified) > 0:
            v_axes.scatter([v_row['longitude'] for v_row in v_unverified],
                           [v_row['latitude'] for v_row in v_unverified],
                           s=34, facecolors='none', edgecolors=v_colour, linewidths=1.2,
                           label=v_label, transform=ccrs.PlateCarree(), zorder=4)

    # Label only what is actually on the map, and only once per place, keeping labels
    # far enough apart to stay readable
    v_minimum_separation = (v_extent[1] - v_extent[0]) * 0.08
    v_labelled_names: set = set()
    v_labelled_points: list = []

    for v_row in sorted(v_rows, key=lambda v_item: v_item['generation']):
        if len(v_labelled_names) >= c_label_limit:
            break
        if v_row['place_name'] in v_labelled_names:
            continue
        if not is_inside(v_row, v_extent):
            continue

        v_too_close = any(
            (abs(v_row['longitude'] - v_longitude) < v_minimum_separation)
            and (abs(v_row['latitude'] - v_latitude) < v_minimum_separation)
            for v_longitude, v_latitude in v_labelled_points)
        if v_too_close:
            continue

        v_labelled_names.add(v_row['place_name'])
        v_labelled_points.append((v_row['longitude'], v_row['latitude']))

        v_axes.annotate(
            v_row['place_name'],
            xy=(v_row['longitude'], v_row['latitude']),
            xycoords=ccrs.PlateCarree()._as_mpl_transform(v_axes),
            xytext=(6, 5), textcoords='offset points',
            fontsize=8, color='#24292f',
            bbox=dict(boxstyle='round,pad=0.25', facecolor='white', alpha=0.75, linewidth=0),
            annotation_clip=True, zorder=5)

    v_unverified_count = len([v_row for v_row in v_rows if v_row['coord_provenance'] == geo.c_provenance_auto])
    v_off_frame = len([v_row for v_row in v_rows if not is_inside(v_row, v_extent)])
    v_persons = len({v_row['person_handle'] for v_row in v_rows})

    v_subtitle = f'{len(v_rows)} events, {v_persons} persons, {len(p_cohort)} in the cohort'
    if v_unverified_count > 0:
        v_subtitle = v_subtitle + f'  ·  {v_unverified_count} on unverified coordinates (hollow)'
    if v_off_frame > 0:
        v_subtitle = v_subtitle + f'  ·  {v_off_frame} outside the frame'

    v_heading = f'{p_year}  ±{p_window} years'
    if v_era > 0:
        v_heading = v_heading + f'   ·   borders as of {v_era}'

    v_axes.set_title(f'{v_heading}\n{v_subtitle}', fontsize=13, loc='left', pad=10)
    v_axes.legend(loc='lower left', fontsize=8, framealpha=0.85)

    v_path = str(Path(p_output_path).joinpath(f'preview_{p_year}.png'))
    v_figure.savefig(v_path, bbox_inches='tight', dpi=c_figure_dots_per_inch)
    plt.close(v_figure)

    logging.info(f'{p_year}: {len(v_rows)} events -> {v_path}')

    return v_path


def render_stills(p_years: list, p_fact_table, p_cohort, p_output_path: str, p_era_library=None) -> list:
    """
    Draws one frame per requested year.

    :param p_years:
    :param p_fact_table: FactTable
    :param p_cohort: Cohort
    :param p_output_path:
    :param p_era_library: an EraLibrary for period borders, or None
    :return: list of files written
    """

    v_written = []

    for v_year in p_years:
        v_path = render_still(v_year, p_fact_table, p_cohort, p_output_path, p_era_library=p_era_library)
        if v_path is not None:
            v_written.append(v_path)

    print('')
    print('=== Preview ===')
    for v_path in v_written:
        print(f'  {v_path}')

    return v_written

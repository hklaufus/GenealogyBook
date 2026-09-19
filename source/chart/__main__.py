import argparse
import logging
import sqlite3
import sys

from pathlib import Path

import language

from . import basemap as basemap_module
from . import chart_config
from . import cohort as cohort_module
from . import extract
from . import geo
from . import geocoder as geocoder_module
from . import report as report_module

c_geocoder_cache_name: str = 'nominatim_cache.json'
c_fact_table_name: str = 'facts.csv'

# The figure is a fixed 12.8 x 7.2 inches, so resolution is a matter of dots per inch
c_resolutions: dict = {'720p': (100, 4000), '1080p': (150, 8000), '1440p': (200, 14000)}


def parse_arguments(p_arguments: list = None):
    """
    :param p_arguments:
    :return: argparse.Namespace
    """

    v_parser = argparse.ArgumentParser(
        prog='python -m chart',
        description='GenealogyChart - an animated map of the places in the start person\'s ancestor tree. '
                    'Reads the Gramps database; never writes to it.')

    v_parser.add_argument('--config', default='../config/config.xml',
                          help='configuration file (default: ../config/config.xml)')
    v_parser.add_argument('--start-person', default=None,
                          help='Gramps ID of the start person, overriding <StartPersonId>')
    v_parser.add_argument('--scope', default=None, choices=sorted(chart_config.ChartConfig.c_valid_scopes),
                          help='who to include, overriding <ChartScope>')
    v_parser.add_argument('--max-generations', type=int, default=None,
                          help='stop after this many generations (0 = unlimited)')

    v_parser.add_argument('--report', action='store_true',
                          help='print the coverage report and update the coordinate worksheet')
    v_parser.add_argument('--no-geocode', action='store_true',
                          help='with --report: do not contact the geocoder, list the gaps only')
    v_parser.add_argument('--include-unreferenced', action='store_true',
                          help='with --report: also geocode places that no event refers to')

    v_parser.add_argument('--animate', action='store_true',
                          help='render the animation to an MP4')
    v_parser.add_argument('--fps', type=int, default=25, help='frames per second (default: 25)')
    v_parser.add_argument('--frames-per-year', type=int, default=4,
                          help='frames per year of history (default: 4)')
    v_parser.add_argument('--from-year', type=int, default=None, help='start the film at this year')
    v_parser.add_argument('--to-year', type=int, default=None, help='end the film at this year')
    v_parser.add_argument('--smoothing-years', type=float, default=6.0,
                          help='camera smoothing time constant, in years (default: 6)')
    v_parser.add_argument('--out', default='chart.mp4', help='output filename (default: chart.mp4)')
    v_parser.add_argument('--no-balloons', action='store_true',
                          help='leave the event labels off the film')
    v_parser.add_argument('--no-kinship', action='store_true',
                          help='leave the descent lines off the film')
    v_parser.add_argument('--resolution', default='720p', choices=('720p', '1080p', '1440p'),
                          help='output resolution (default: 720p)')
    v_parser.add_argument('--bitrate', type=int, default=None,
                          help='video bitrate in kbit/s; scales with the resolution by default')
    v_parser.add_argument('--no-title', action='store_true',
                          help='leave the opening title card off the film')
    v_parser.add_argument('--no-cities', action='store_true',
                          help='leave the landmark cities off the map')
    v_parser.add_argument('--terrain', default='50m', choices=('50m', '10m', 'none'),
                          help='terrain colouring under the map (default: 50m)')

    v_parser.add_argument('--preview', default=None, metavar='YEAR[,YEAR...]',
                          help='render a still frame for each year instead of an animation')
    v_parser.add_argument('--borders', action='store_true',
                          help='draw the period country borders. Off by default: the '
                               'historical outlines are digitised for continental maps '
                               'and at the scale this film usually sits at they diverge '
                               'from the real coastline, so they cut across water.')
    v_parser.add_argument('--prefetch-eras', action='store_true',
                          help='download and simplify every border era the data spans, then stop')

    v_parser.add_argument('--strict-coords', action='store_true',
                          help='use only coordinates from Gramps or verified worksheet rows')
    v_parser.add_argument('--verbose', action='store_true', help='log debug messages')

    return v_parser.parse_args(p_arguments)


def open_database(p_path: str):
    """
    Opens the Gramps database read-only, so the chart cannot corrupt it.

    :param p_path:
    :return: sqlite3.Cursor
    """

    v_file = Path(p_path)
    if not v_file.exists():
        logging.warning(f'Database "{v_file}" does not exist. Current working directory: {Path.cwd()}')
        sys.exit('Aborting programme')

    v_connection = sqlite3.connect(f'file:{p_path}?mode=ro', uri=True)

    return v_connection, v_connection.cursor()


def build_pipeline(p_configuration, p_cursor, p_strict_coords: bool = False):
    """
    Runs the read-only half of the pipeline: places, cohort, facts.

    :param p_configuration: ChartConfig
    :param p_cursor:
    :param p_strict_coords: ignore auto-filled coordinates that were never checked
    :return: (PlaceIndex, Cohort, FactTable)
    """

    from . import gramps_cache

    v_place_index = geo.PlaceIndex(p_cursor, p_geocache_path=p_configuration.__geocache_path__)
    logging.info(f'Read {len(v_place_index)} places')

    if p_strict_coords:
        v_dropped = v_place_index.drop_unverified_geocache()
        logging.info(f'--strict-coords: ignoring {v_dropped} unverified auto-filled coordinates')

    v_start_person_handle = cohort_module.get_start_person_handle(p_configuration.__start_person_id__, p_cursor)
    if v_start_person_handle is None:
        logging.warning(f'No person with Gramps ID "{p_configuration.__start_person_id__}" in the database')
        sys.exit('Aborting programme')

    v_cache = gramps_cache.GrampsCache(p_cursor)

    v_cohort = cohort_module.Cohort(
        p_start_person_handle=v_start_person_handle,
        p_cache=v_cache,
        p_scope=p_configuration.__scope__,
        p_max_generations=p_configuration.__max_generations__)

    v_fact_table = extract.FactTable(p_cohort=v_cohort, p_cache=v_cache, p_place_index=v_place_index)

    return v_place_index, v_cohort, v_fact_table


def main(p_arguments: list = None) -> int:
    """
    :param p_arguments:
    :return: int, the process exit code
    """

    v_arguments = parse_arguments(p_arguments)

    logging.basicConfig(format='%(module)s:%(funcName)s:%(levelname)s:%(message)s',
                        level=logging.DEBUG if v_arguments.verbose else logging.INFO)

    v_configuration = chart_config.ChartConfig(v_arguments.config)

    if v_arguments.start_person is not None:
        v_configuration.__start_person_id__ = v_arguments.start_person
    if v_arguments.scope is not None:
        v_configuration.__scope__ = v_arguments.scope
    if v_arguments.max_generations is not None:
        v_configuration.__max_generations__ = v_arguments.max_generations

    language.set_language(v_configuration.__language__)

    v_connection, v_cursor = open_database(v_configuration.__database_path__)

    try:
        v_place_index, v_cohort, v_fact_table = build_pipeline(
            v_configuration, v_cursor, p_strict_coords=v_arguments.strict_coords)

        if v_arguments.report:
            v_report = report_module.CoverageReport(
                p_cursor=v_cursor, p_place_index=v_place_index,
                p_cohort=v_cohort, p_fact_table=v_fact_table)
            v_report.print_report()

            v_place_geocoder = None
            if not v_arguments.no_geocode:
                v_cache_path = str(Path(v_configuration.__chart_path__).joinpath(c_geocoder_cache_name))
                v_place_geocoder = geocoder_module.PlaceGeocoder(
                    p_geocoder=geocoder_module.NominatimGeocoder(v_cache_path),
                    p_place_index=v_place_index)

            v_statistics = v_report.write_geocache(
                p_path=v_configuration.__geocache_path__,
                p_geocoder=v_place_geocoder,
                p_include_unreferenced=v_arguments.include_unreferenced)

            print('')
            print('=== Coordinate worksheet ===')
            print(f'file                            : {v_configuration.__geocache_path__}')
            print(f'rows                            : {v_statistics["total"]}')
            print(f'  kept (checked by hand)        : {v_statistics["kept"]}')
            print(f'  geocoded now                  : {v_statistics["geocoded"]}')
            print(f'    passed every check (OK)     : {v_statistics["ok"]}')
            print(f'    needs checking (CHECK)      : {v_statistics["check"]}')
            print(f'    inherits from a parent      : {v_statistics["inherits"]}')
            print(f'    needs you (FAILED)          : {v_statistics["failed"]}')
            print(f'dated events unlocked if accepted: {v_statistics["unlocked"]}')
            if v_statistics['geocoded'] > 0:
                print('')
                print('Check the rows, then copy the coordinates into Gramps. Mark a row you have')
                print('checked in the "checked" column; regenerating never overwrites those.')

                # The coverage above was measured before the worksheet was filled, so
                # show what the chart can draw now that it has been.
                v_place_index.read_geocache(v_configuration.__geocache_path__)
                v_fact_table = extract.FactTable(
                    p_cohort=v_cohort, p_cache=v_cohort.__cache__, p_place_index=v_place_index)
                v_report.print_coverage(p_title='Coverage after autofill', p_fact_table=v_fact_table)

            v_fact_path = str(Path(v_configuration.__chart_path__).joinpath(c_fact_table_name))
            v_fact_table.write_csv(v_fact_path)
            print(f'\nFact table written to {v_fact_path}')

        if v_arguments.prefetch_eras:
            v_first_year, v_last_year = v_fact_table.get_year_range()
            v_library = basemap_module.EraLibrary(v_configuration.__basemap_path__)
            v_eras = v_library.prefetch(list(range(v_first_year, v_last_year + 1, 10)) + [v_last_year])

            print('')
            print('=== Border eras ===')
            print(f'cache      : {v_configuration.__basemap_path__}')
            print(f'data spans : {v_first_year} .. {v_last_year}')
            print(f'eras ready : {", ".join(str(v_era) for v_era in v_eras)}')

        if v_arguments.animate:
            from . import camera as camera_module
            from . import render as render_module
            from . import timeline as timeline_module
            from . import trajectory as trajectory_module

            v_timeline = timeline_module.Timeline(
                p_fact_table=v_fact_table,
                p_frames_per_year=v_arguments.frames_per_year,
                p_frames_per_second=v_arguments.fps,
                p_from_year=v_arguments.from_year,
                p_to_year=v_arguments.to_year)

            v_trajectories = trajectory_module.TrajectorySet(p_fact_table=v_fact_table, p_cohort=v_cohort)

            v_aspect = render_module.c_figure_size_inches[0] / render_module.c_figure_size_inches[1]
            v_camera = camera_module.Camera(
                p_timeline=v_timeline, p_trajectory_set=v_trajectories,
                p_aspect=v_aspect, p_smoothing_years=v_arguments.smoothing_years)

            v_library = basemap_module.EraLibrary(v_configuration.__basemap_path__)
            v_terrain = None
            if v_arguments.terrain != 'none':
                v_terrain = basemap_module.TerrainImage(
                    v_configuration.__basemap_path__, p_name=v_arguments.terrain)
            v_rasters = basemap_module.RasterCache(
                v_library, p_terrain=v_terrain, p_draw_borders=v_arguments.borders)

            v_schedule = None
            if not v_arguments.no_balloons:
                from . import balloon as balloon_module

                v_schedule = balloon_module.BalloonSchedule(
                    p_events=v_trajectories.get_events(
                        p_categories={extract.c_category_vital, extract.c_category_family}))

            v_kinship = None
            if not v_arguments.no_kinship:
                v_kinship = extract.build_kinship_edges(
                    p_cohort=v_cohort, p_cache=v_cohort.__cache__,
                    p_place_index=v_place_index, p_fact_table=v_fact_table)

            v_city_index = None
            if not v_arguments.no_cities:
                from . import cities as cities_module

                v_city_index = cities_module.CityIndex(v_configuration.__basemap_path__)

            v_dots_per_inch, v_default_bitrate = c_resolutions[v_arguments.resolution]

            v_title = ''
            v_subtitle = ''
            if not v_arguments.no_title:
                v_subject = v_cohort.get_member(
                    cohort_module.get_start_person_handle(v_configuration.__start_person_id__, v_cursor))
                v_title = v_configuration.__title__
                v_first, v_last = v_fact_table.get_year_range()
                v_subtitle = f'{v_first} - {v_last}'
                if v_subject is not None:
                    v_person = v_cohort.__cache__.get_person(v_subject.__handle__)
                    v_subtitle = (f'{v_person.__given_names__} {v_person.__surname__}'
                                  f'  ·  {v_first} - {v_last}')

            v_path = render_module.render_animation(
                p_timeline=v_timeline, p_camera=v_camera, p_trajectory_set=v_trajectories,
                p_raster_cache=v_rasters, p_output_path=v_configuration.__chart_path__,
                p_filename=v_arguments.out,
                p_balloon_schedule=v_schedule, p_kinship_edges=v_kinship,
                p_title=v_title, p_subtitle=v_subtitle, p_city_index=v_city_index,
                p_dots_per_inch=v_dots_per_inch,
                p_bitrate=v_arguments.bitrate or v_default_bitrate)

            print('')
            print('=== Animation ===')
            print(f'file     : {v_path}')
            print(f'frames   : {len(v_timeline)} at {v_timeline.get_frames_per_second()} fps')
            print(f'duration : {v_timeline.get_duration_seconds():.0f} seconds')
            if v_schedule is not None:
                print(f'labels   : {len(v_schedule)} shown, '
                      f'{v_schedule.get_dropped_count()} events left unlabelled (slots busy)')
            if v_kinship is not None:
                print(f'descent  : {len(v_kinship)} lines from a parent\'s birthplace to a child\'s')

        if v_arguments.preview is not None:
            from . import preview as preview_module

            v_library = None
            if v_arguments.borders:
                v_library = basemap_module.EraLibrary(v_configuration.__basemap_path__)

            v_years = [int(v_item.strip()) for v_item in v_arguments.preview.split(',') if len(v_item.strip()) > 0]
            preview_module.render_stills(
                p_years=v_years,
                p_fact_table=v_fact_table,
                p_cohort=v_cohort,
                p_output_path=v_configuration.__chart_path__,
                p_era_library=v_library)

        if (not v_arguments.report) and (v_arguments.preview is None) \
                and (not v_arguments.prefetch_eras) and (not v_arguments.animate):
            logging.info('Nothing to do. Use --report or --preview. See --help.')

    finally:
        v_connection.close()

    return 0


if __name__ == '__main__':
    sys.exit(main())

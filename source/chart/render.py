import logging
import time

from pathlib import Path

import matplotlib
matplotlib.use('Agg')

import matplotlib.animation as manimation
import matplotlib.image as mimage
import matplotlib.pyplot as plt
import numpy

from matplotlib.collections import LineCollection


c_figure_size_inches: tuple = (12.8, 7.2)   # 16:9
c_figure_dots_per_inch: int = 100
c_bitrate: int = 4000

# Frames over which a new basemap tile fades in. Within an era the tiles are crops of
# the same map and the swap is invisible, but at an era boundary the borders change,
# and a hard cut there would look like a glitch rather than like history.
c_tile_fade_frames: int = 8

c_background: str = '#dfe9f3'
c_text_colour: str = '#24292f'
c_muted_colour: str = '#57606a'

# An event stays visible for a moment after it happens, as a ring that expands and fades
c_event_window_years: float = 2.5
c_event_ring_base: float = 90.0
c_event_ring_growth: float = 900.0

c_person_marker_size: float = 44.0
c_migration_colour: str = '#bf3989'
c_migration_width: float = 1.3
c_arc_bulge: float = 0.18
c_arc_points: int = 24

c_generation_colourmap: str = 'cividis'


def make_arc(p_from: tuple, p_to: tuple, p_progress: float):
    """
    A gently curved path between two places.

    A straight line between two towns reads as a ruler mark; a slight bow reads as a
    journey. The curve is drawn progressively so a move takes visible time.

    :param p_from: (longitude, latitude)
    :param p_to: (longitude, latitude)
    :param p_progress: 0..1, how much of the arc to draw
    :return: numpy array of points, shape (n, 2)
    """

    v_start = numpy.array(p_from, dtype=float)
    v_end = numpy.array(p_to, dtype=float)

    v_middle = (v_start + v_end) / 2.0
    v_delta = v_end - v_start

    # Push the control point sideways, perpendicular to the line
    v_normal = numpy.array([-v_delta[1], v_delta[0]])
    v_control = v_middle + v_normal * c_arc_bulge

    v_t = numpy.linspace(0.0, max(min(p_progress, 1.0), 0.0), c_arc_points).reshape(-1, 1)

    return (1 - v_t) ** 2 * v_start + 2 * (1 - v_t) * v_t * v_control + v_t ** 2 * v_end


class Animator:
    """
    Draws the film.

    The whole design turns on one decision: cartopy is never called inside the loop.
    It reprojects and redraws its features whenever the axes extent changes, and the
    extent is precisely what changes on every frame, so a live GeoAxes would pay the
    full cost 1800 times and blitting could not help. Instead the basemap arrives as a
    pre-rendered image (basemap.RasterCache), the axes are ordinary longitude and
    latitude axes, and moving the camera is two calls to set_xlim and set_ylim.
    """

    __timeline__ = None
    __camera__ = None
    __trajectories__ = None
    __raster_cache__ = None
    __aspect__: float = None

    __figure__ = None
    __axes__ = None
    __current_image__ = None
    __previous_image__ = None
    __current_tile__: str = None
    __fade_counter__: int = 0

    __verified_scatter__ = None
    __unverified_scatter__ = None
    __event_scatter__ = None
    __migration_lines__ = None
    __year_text__ = None
    __era_text__ = None
    __status_text__ = None

    __generation_range__: tuple = None
    __last_log_time__: float = 0.0

    def __init__(self, p_timeline, p_camera, p_trajectory_set, p_raster_cache, p_aspect: float):
        self.__timeline__ = p_timeline
        self.__camera__ = p_camera
        self.__trajectories__ = p_trajectory_set
        self.__raster_cache__ = p_raster_cache
        self.__aspect__ = p_aspect
        self.__generation_range__ = p_trajectory_set.get_generation_range()

        self.__build_figure__()

    def __build_figure__(self) -> None:
        """
        Creates every artist once. Nothing is added or removed after this.

        :return: None
        """

        self.__figure__ = plt.figure(figsize=c_figure_size_inches, dpi=c_figure_dots_per_inch)
        self.__figure__.patch.set_facecolor(c_background)

        self.__axes__ = self.__figure__.add_axes([0.0, 0.0, 1.0, 1.0])
        self.__axes__.set_facecolor(c_background)
        self.__axes__.set_axis_off()

        # Deliberately 'auto'. The latitude correction is already baked into the camera
        # extents, whose height is width * cos(latitude) / figure aspect, so the axes
        # should stretch those limits to fill the frame exactly. Setting an aspect ratio
        # here as well would make matplotlib shrink the axes box to satisfy it and leave
        # empty bands above and below the map.
        self.__axes__.set_aspect('auto')

        # aspect='auto' on the images themselves, not only on the axes: imshow resets the
        # axes aspect to 'equal' when it is created, which would undo the line above and
        # leave the map in a letterboxed band.
        self.__previous_image__ = self.__axes__.imshow(
            numpy.zeros((2, 2, 4)), extent=[0, 1, 0, 1], origin='upper', zorder=0,
            alpha=0.0, aspect='auto')
        self.__current_image__ = self.__axes__.imshow(
            numpy.zeros((2, 2, 4)), extent=[0, 1, 0, 1], origin='upper', zorder=1,
            alpha=0.0, aspect='auto')

        self.__migration_lines__ = LineCollection(
            [], colors=c_migration_colour, linewidths=c_migration_width, zorder=3)
        self.__axes__.add_collection(self.__migration_lines__)

        self.__event_scatter__ = self.__axes__.scatter(
            [], [], s=[], facecolors='none', edgecolors=[], linewidths=1.4, zorder=5)

        self.__verified_scatter__ = self.__axes__.scatter(
            [], [], s=c_person_marker_size, c=[], cmap=c_generation_colourmap,
            vmin=self.__generation_range__[0], vmax=self.__generation_range__[1],
            edgecolors='white', linewidths=0.5, zorder=6)

        self.__unverified_scatter__ = self.__axes__.scatter(
            [], [], s=c_person_marker_size, facecolors='none', edgecolors=[],
            linewidths=1.0, zorder=6)

        self.__year_text__ = self.__figure__.text(
            0.018, 0.94, '', fontsize=30, color=c_text_colour, weight='light', ha='left', va='top')
        self.__era_text__ = self.__figure__.text(
            0.018, 0.885, '', fontsize=11, color=c_muted_colour, ha='left', va='top')
        self.__status_text__ = self.__figure__.text(
            0.018, 0.028, '', fontsize=9, color=c_muted_colour, ha='left', va='bottom')

    def __update_basemap__(self, p_moment: float, p_extent: list) -> int:
        """
        Makes sure the right basemap tile is under the camera.

        :param p_moment: decimal year
        :param p_extent: the camera's current extent
        :return: the era year on screen
        """

        v_path, v_tile_extent, v_era = self.__raster_cache__.get(int(p_moment), p_extent)
        v_key = str(v_path)

        if v_key != self.__current_tile__:
            v_image = mimage.imread(str(v_path))

            if self.__current_tile__ is not None:
                # Hand the outgoing tile to the lower artist and cross-fade
                self.__previous_image__.set_data(self.__current_image__.get_array())
                self.__previous_image__.set_extent(self.__current_image__.get_extent())
                self.__previous_image__.set_alpha(1.0)
                self.__fade_counter__ = c_tile_fade_frames
            else:
                self.__fade_counter__ = 0

            self.__current_image__.set_data(v_image)
            self.__current_image__.set_extent([v_tile_extent[0], v_tile_extent[1],
                                               v_tile_extent[2], v_tile_extent[3]])
            self.__current_tile__ = v_key

        if self.__fade_counter__ > 0:
            self.__current_image__.set_alpha(1.0 - self.__fade_counter__ / c_tile_fade_frames)
            self.__fade_counter__ = self.__fade_counter__ - 1
        else:
            self.__current_image__.set_alpha(1.0)
            self.__previous_image__.set_alpha(0.0)

        return v_era

    def draw_frame(self, p_frame: int):
        """
        Updates every artist for one frame.

        :param p_frame:
        :return: the artists, for matplotlib
        """

        v_moment = self.__timeline__.get_moment(p_frame)
        v_extent = self.__camera__.get_extent(p_frame)

        v_era = self.__update_basemap__(v_moment, v_extent)

        self.__axes__.set_xlim(v_extent[0], v_extent[1])
        self.__axes__.set_ylim(v_extent[2], v_extent[3])

        v_positions = self.__trajectories__.get_positions(v_moment)

        v_verified = [v_position for v_position in v_positions if v_position['verified']]
        v_unverified = [v_position for v_position in v_positions if not v_position['verified']]

        self.__set_people__(self.__verified_scatter__, v_verified, p_filled=True)
        self.__set_people__(self.__unverified_scatter__, v_unverified, p_filled=False)

        self.__set_events__(v_moment)
        self.__set_migrations__(v_moment)

        self.__year_text__.set_text(self.__timeline__.get_year_label(p_frame))
        self.__era_text__.set_text(f'borders as of {v_era}' if v_era > 0 else '')
        self.__status_text__.set_text(
            f'{len(v_positions)} people on the map'
            + (f'  ·  {len(v_unverified)} on unverified coordinates' if len(v_unverified) > 0 else ''))

        self.__log_progress__(p_frame)

        return (self.__current_image__, self.__previous_image__, self.__verified_scatter__,
                self.__unverified_scatter__, self.__event_scatter__, self.__migration_lines__,
                self.__year_text__, self.__era_text__, self.__status_text__)

    def __set_people__(self, p_scatter, p_positions: list, p_filled: bool) -> None:
        """
        :param p_scatter:
        :param p_positions:
        :param p_filled: filled markers for verified coordinates, hollow for guesses
        :return: None
        """

        if len(p_positions) == 0:
            p_scatter.set_offsets(numpy.empty((0, 2)))
            if p_filled:
                p_scatter.set_array(numpy.array([]))
            return

        v_offsets = numpy.array([[v_position['longitude'], v_position['latitude']]
                                 for v_position in p_positions])
        p_scatter.set_offsets(v_offsets)

        v_generations = numpy.array([v_position['generation'] for v_position in p_positions], dtype=float)

        if p_filled:
            p_scatter.set_array(v_generations)
        else:
            v_colourmap = plt.get_cmap(c_generation_colourmap)
            v_low, v_high = self.__generation_range__
            v_span = max(v_high - v_low, 1)
            p_scatter.set_edgecolors([v_colourmap((v_generation - v_low) / v_span)
                                      for v_generation in v_generations])

    def __set_events__(self, p_moment: float) -> None:
        """
        Draws each recent event as a ring that expands and fades.

        :param p_moment:
        :return: None
        """

        v_recent = self.__trajectories__.get_recent_events(p_moment, c_event_window_years)

        if len(v_recent) == 0:
            self.__event_scatter__.set_offsets(numpy.empty((0, 2)))
            self.__event_scatter__.set_sizes(numpy.array([]))
            self.__event_scatter__.set_edgecolors(numpy.empty((0, 4)))
            return

        from . import preview

        v_offsets = []
        v_sizes = []
        v_colours = []

        for v_event, v_freshness in v_recent:
            v_offsets.append([v_event['longitude'], v_event['latitude']])
            v_sizes.append(c_event_ring_base + c_event_ring_growth * (1.0 - v_freshness))

            v_colour = matplotlib.colors.to_rgba(
                preview.c_category_colours.get(v_event['category'], '#8b949e'))
            v_colours.append((v_colour[0], v_colour[1], v_colour[2], v_freshness))

        self.__event_scatter__.set_offsets(numpy.array(v_offsets))
        self.__event_scatter__.set_sizes(numpy.array(v_sizes))
        self.__event_scatter__.set_edgecolors(v_colours)

    def __set_migrations__(self, p_moment: float) -> None:
        """
        Draws the moves currently under way.

        :param p_moment:
        :return: None
        """

        v_active = self.__trajectories__.get_active_migrations(p_moment)

        if len(v_active) == 0:
            self.__migration_lines__.set_segments([])
            return

        v_segments = []
        v_colours = []

        v_base = matplotlib.colors.to_rgba(c_migration_colour)

        for v_migration, v_progress, v_alpha in v_active:
            v_segments.append(make_arc(
                (v_migration.__from_longitude__, v_migration.__from_latitude__),
                (v_migration.__to_longitude__, v_migration.__to_latitude__),
                v_progress))
            v_colours.append((v_base[0], v_base[1], v_base[2], v_alpha * 0.8))

        self.__migration_lines__.set_segments(v_segments)
        self.__migration_lines__.set_colors(v_colours)

    def __log_progress__(self, p_frame: int) -> None:
        """
        :param p_frame:
        :return: None
        """

        v_now = time.monotonic()
        if v_now - self.__last_log_time__ < 5.0:
            return

        self.__last_log_time__ = v_now
        v_total = len(self.__timeline__)
        logging.info(f'  frame {p_frame + 1}/{v_total} ({100.0 * (p_frame + 1) / v_total:.0f}%)')

    def write(self, p_path: str) -> str:
        """
        Renders every frame and encodes the film.

        :param p_path:
        :return: the file written
        """

        v_frames = len(self.__timeline__)
        v_frames_per_second = self.__timeline__.get_frames_per_second()

        logging.info(f'Rendering {v_frames} frames at {v_frames_per_second} fps '
                     f'({self.__timeline__.get_duration_seconds():.0f} seconds)')

        v_animation = manimation.FuncAnimation(
            self.__figure__, self.draw_frame, frames=v_frames, blit=False, interval=1000 / v_frames_per_second)

        v_writer = manimation.FFMpegWriter(
            fps=v_frames_per_second, bitrate=c_bitrate,
            metadata={'title': 'GenealogyChart', 'comment': 'Boundaries: historical-basemaps (GPL-3.0). '
                                                            'Physical geography: Natural Earth.'})

        v_started = time.monotonic()
        v_animation.save(str(p_path), writer=v_writer, dpi=c_figure_dots_per_inch)
        plt.close(self.__figure__)

        logging.info(f'Wrote {p_path} in {time.monotonic() - v_started:.0f} seconds')

        return str(p_path)


def render_animation(p_timeline, p_camera, p_trajectory_set,
                     p_raster_cache, p_output_path: str, p_filename: str = 'chart.mp4') -> str:
    """
    Convenience entry point.

    :param p_timeline:
    :param p_camera:
    :param p_trajectory_set:
    :param p_raster_cache:
    :param p_output_path:
    :param p_filename:
    :return: the file written
    """

    v_aspect = c_figure_size_inches[0] / c_figure_size_inches[1]

    v_animator = Animator(
        p_timeline=p_timeline, p_camera=p_camera, p_trajectory_set=p_trajectory_set,
        p_raster_cache=p_raster_cache, p_aspect=v_aspect)

    return v_animator.write(str(Path(p_output_path).joinpath(p_filename)))

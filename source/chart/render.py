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

from . import balloon as balloon_module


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

# A kinship edge runs from where a couple married to where their child was born. It is
# drawn more quietly than a migration: descent is the background of the film, movement
# is the event in it.
c_kinship_colour: str = '#1a7f5a'
c_kinship_width: float = 0.9
c_kinship_draw_years: float = 2.0
c_kinship_fade_years: float = 3.0
c_kinship_alpha: float = 0.45

c_balloon_font_size: float = 8.5
c_balloon_text_colour: str = '#1c2128'
c_balloon_face_colour: str = '#ffffff'
c_balloon_leader_colour: str = '#57606a'

# A label must be at least this much inside the frame to be worth drawing at all
c_balloon_minimum_visible: float = 0.92

c_generation_colourmap: str = 'cividis'

c_credit_text: str = ('Boundaries: historical-basemaps (GPL-3.0)  ·  '
                      'Geography: Natural Earth  ·  Geocoding: OpenStreetMap (ODbL)')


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

    __balloon_schedule__ = None
    __balloon_artists__: list = None
    __balloon_offsets__: dict = None
    __kinship_edges__: list = None
    __kinship_lines__ = None

    __generation_range__: tuple = None
    __last_log_time__: float = 0.0

    def __init__(self, p_timeline, p_camera, p_trajectory_set, p_raster_cache, p_aspect: float,
                 p_balloon_schedule=None, p_kinship_edges: list = None):
        self.__timeline__ = p_timeline
        self.__camera__ = p_camera
        self.__trajectories__ = p_trajectory_set
        self.__raster_cache__ = p_raster_cache
        self.__aspect__ = p_aspect
        self.__balloon_schedule__ = p_balloon_schedule
        self.__kinship_edges__ = p_kinship_edges if p_kinship_edges is not None else []
        self.__balloon_offsets__ = {}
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

        # Kinship sits below migration: descent is the background, movement the event
        self.__kinship_lines__ = LineCollection(
            [], colors=c_kinship_colour, linewidths=c_kinship_width, zorder=2)
        self.__axes__.add_collection(self.__kinship_lines__)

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

        # One annotation per balloon slot, created once and reused. The schedule assigns
        # each event to a slot for its whole lifetime, so a slot's text changes only when
        # one balloon has finished fading and the next has not yet appeared.
        self.__balloon_artists__ = []
        v_slots = balloon_module.c_maximum_concurrent if self.__balloon_schedule__ is not None else 0

        for _ in range(v_slots):
            v_annotation = self.__axes__.annotate(
                '', xy=(0.0, 0.0), xytext=(0.0, 0.0), textcoords='offset points',
                fontsize=c_balloon_font_size, color=c_balloon_text_colour,
                ha='center', va='center', annotation_clip=True, zorder=8,
                bbox={'boxstyle': 'round,pad=0.30', 'facecolor': c_balloon_face_colour,
                      'edgecolor': 'none', 'alpha': 0.82},
                arrowprops={'arrowstyle': '-', 'linewidth': 0.6,
                            'color': c_balloon_leader_colour, 'shrinkA': 0.0, 'shrinkB': 3.0})
            v_annotation.set_visible(False)
            self.__balloon_artists__.append(v_annotation)

        self.__build_legend__()

        self.__figure__.text(
            0.982, 0.028, c_credit_text, fontsize=7, color=c_muted_colour, ha='right', va='bottom')

    def __build_legend__(self) -> None:
        """
        A small strip showing which colour means which generation.

        Without it the colouring is decoration; with it the viewer can read how far back
        any dot on the map sits.

        :return: None
        """

        v_low, v_high = self.__generation_range__

        v_axes = self.__figure__.add_axes([0.822, 0.075, 0.160, 0.013])
        v_axes.imshow(numpy.linspace(0.0, 1.0, 256).reshape(1, -1),
                      cmap=c_generation_colourmap, aspect='auto')
        v_axes.set_xticks([])
        v_axes.set_yticks([])
        for v_spine in v_axes.spines.values():
            v_spine.set_visible(False)

        self.__figure__.text(0.822, 0.098, f'generation {v_low}', fontsize=7.5,
                             color=c_muted_colour, ha='left', va='bottom')
        self.__figure__.text(0.982, 0.098, f'{v_high}', fontsize=7.5,
                             color=c_muted_colour, ha='right', va='bottom')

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
        self.__set_kinship__(v_moment)
        self.__set_migrations__(v_moment)
        self.__set_balloons__(v_moment, v_positions)

        self.__year_text__.set_text(self.__timeline__.get_year_label(p_frame))
        self.__era_text__.set_text(f'borders as of {v_era}' if v_era > 0 else '')
        self.__status_text__.set_text(
            f'{len(v_positions)} people on the map'
            + (f'  ·  {len(v_unverified)} on unverified coordinates' if len(v_unverified) > 0 else ''))

        self.__log_progress__(p_frame)

        return ((self.__current_image__, self.__previous_image__, self.__verified_scatter__,
                 self.__unverified_scatter__, self.__event_scatter__, self.__migration_lines__,
                 self.__kinship_lines__, self.__year_text__, self.__era_text__, self.__status_text__)
                + tuple(self.__balloon_artists__))

    def __set_kinship__(self, p_moment: float) -> None:
        """
        Draws the descent lines currently in play.

        :param p_moment:
        :return: None
        """

        v_segments = []
        v_colours = []

        v_base = matplotlib.colors.to_rgba(c_kinship_colour)

        for v_edge in self.__kinship_edges__:
            v_age = p_moment - v_edge.__moment__

            if v_age < 0.0:
                continue
            if v_age > (c_kinship_draw_years + c_kinship_fade_years):
                continue

            v_progress = min(v_age / c_kinship_draw_years, 1.0)

            if v_age <= c_kinship_draw_years:
                v_alpha = c_kinship_alpha
            else:
                v_alpha = c_kinship_alpha * (1.0 - (v_age - c_kinship_draw_years) / c_kinship_fade_years)

            if v_alpha <= 0.0:
                continue

            v_segments.append(make_arc(
                (v_edge.__from_longitude__, v_edge.__from_latitude__),
                (v_edge.__to_longitude__, v_edge.__to_latitude__),
                v_progress))
            v_colours.append((v_base[0], v_base[1], v_base[2], v_alpha))

        self.__kinship_lines__.set_segments(v_segments)
        if len(v_colours) > 0:
            self.__kinship_lines__.set_colors(v_colours)

    def __set_balloons__(self, p_moment: float, p_positions: list) -> None:
        """
        Places the labels for the events currently on screen.

        Each label is put in the emptiest of eight positions around its anchor, avoiding
        the other people on the map and the labels already placed this frame. Placement
        happens in display coordinates, because crowding is a property of the picture and
        not of the map: two towns a degree apart are far apart when the camera is close
        and on top of each other when it is not.

        :param p_moment:
        :param p_positions: the people currently drawn, used as obstacles
        :return: None
        """

        if self.__balloon_schedule__ is None:
            return

        for v_artist in self.__balloon_artists__:
            v_artist.set_visible(False)

        v_active = self.__balloon_schedule__.get_active(p_moment)
        if len(v_active) == 0:
            return

        v_transform = self.__axes__.transData
        v_box = self.__axes__.get_window_extent()
        v_axes_box = (v_box.x0, v_box.y0, v_box.x1, v_box.y1)

        v_obstacles = []
        if len(p_positions) > 0:
            v_obstacles = v_transform.transform(
                [(v_position['longitude'], v_position['latitude']) for v_position in p_positions]).tolist()

        v_placed = []

        for v_balloon, v_alpha in v_active:
            v_slot = v_balloon.__slot__
            if v_slot >= len(self.__balloon_artists__):
                continue

            v_event = v_balloon.__event__
            v_anchor = v_transform.transform((v_event['longitude'], v_event['latitude']))

            v_offset, v_box_rectangle = balloon_module.choose_placement(
                p_anchor=(v_anchor[0], v_anchor[1]),
                p_text=v_event['label'],
                p_other_anchors=v_obstacles,
                p_placed_boxes=v_placed,
                p_axes_box=v_axes_box,
                p_previous_offset=self.__balloon_offsets__.get(v_slot),
                p_font_size=c_balloon_font_size,
                p_pixels_per_point=self.__figure__.dpi / 72.0)

            self.__balloon_offsets__[v_slot] = v_offset

            # Where several events share one place there may simply be nowhere for the
            # label to go. Half a label is worse than none, so it is dropped for these
            # frames and comes back as soon as the camera makes room. The slot keeps its
            # assignment either way, so the label never jumps to a different event.
            v_box_area = max((v_box_rectangle[2] - v_box_rectangle[0])
                             * (v_box_rectangle[3] - v_box_rectangle[1]), 1.0)
            v_inside = balloon_module.get_overlap_area(v_box_rectangle, v_axes_box) / v_box_area
            if v_inside < c_balloon_minimum_visible:
                continue

            v_placed.append(v_box_rectangle)

            v_artist = self.__balloon_artists__[v_slot]
            v_artist.set_visible(True)
            v_artist.set_text(v_event['label'])
            v_artist.xy = (v_event['longitude'], v_event['latitude'])
            v_artist.set_position(v_offset)
            v_artist.set_alpha(v_alpha)

            v_patch = v_artist.get_bbox_patch()
            if v_patch is not None:
                v_patch.set_alpha(0.82 * v_alpha)

            if v_artist.arrow_patch is not None:
                v_artist.arrow_patch.set_alpha(0.7 * v_alpha)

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


def render_animation(p_timeline, p_camera, p_trajectory_set, p_raster_cache,
                     p_output_path: str, p_filename: str = 'chart.mp4',
                     p_balloon_schedule=None, p_kinship_edges: list = None) -> str:
    """
    Convenience entry point.

    :param p_timeline:
    :param p_camera:
    :param p_trajectory_set:
    :param p_raster_cache:
    :param p_output_path:
    :param p_filename:
    :param p_balloon_schedule: a BalloonSchedule, or None for no labels
    :param p_kinship_edges: list of KinshipEdge, or None for no descent lines
    :return: the file written
    """

    v_aspect = c_figure_size_inches[0] / c_figure_size_inches[1]

    v_animator = Animator(
        p_timeline=p_timeline, p_camera=p_camera, p_trajectory_set=p_trajectory_set,
        p_raster_cache=p_raster_cache, p_aspect=v_aspect,
        p_balloon_schedule=p_balloon_schedule, p_kinship_edges=p_kinship_edges)

    return v_animator.write(str(Path(p_output_path).joinpath(p_filename)))

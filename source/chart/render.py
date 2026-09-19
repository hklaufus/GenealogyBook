import logging
import time

from pathlib import Path

import matplotlib
matplotlib.use('Agg')

import matplotlib.animation as manimation
import matplotlib.image as mimage
import matplotlib.pyplot as plt
import numpy

import matplotlib.patheffects as patheffects

from matplotlib.collections import LineCollection

from . import balloon as balloon_module
from . import palette
from . import signs


c_figure_size_inches: tuple = (12.8, 7.2)   # 16:9
c_figure_dots_per_inch: int = 100
c_bitrate: int = 4000

# Frames over which a new basemap tile fades in. Within an era the tiles are crops of
# the same map and the swap is invisible, but at an era boundary the borders change,
# and a hard cut there would look like a glitch rather than like history.
c_tile_fade_frames: int = 8

# How much of the tile beyond the visible frame to keep, and how coarsely the crop
# window is quantised, so a slow pan reuses one slice for many frames
c_crop_margin: float = 0.25
c_crop_quantum: int = 64

c_title_hold_seconds: float = 2.5
c_title_fade_seconds: float = 2.0

c_background: str = palette.c_surface_water
c_text_colour: str = palette.c_ink
c_muted_colour: str = palette.c_ink_muted

# An event stays visible for a moment after it happens, as a ring that expands and fades
c_event_window_years: float = 2.5
c_event_ring_base: float = 90.0
c_event_ring_growth: float = 900.0

c_person_marker_size: float = 44.0

# Terrain colouring moved the surface out from under the validated palette: on open
# sea every mark fell below the 3:1 contrast minimum, and washing the terrain pale
# enough to fix that (alpha 0.35) still only reached 2.85 while throwing away the
# colour the terrain was added for. So the marks carry a light halo instead, which is
# the secondary encoding a contrast warning obliges - a mark is then read against its
# own halo rather than against whatever happens to be behind it.
c_halo_colour: str = '#ffffff'
c_halo_alpha: float = 0.75
c_halo_extra_size: float = 90.0
c_halo_line_width: float = 2.6
c_migration_colour: str = palette.c_migration
c_migration_width: float = 1.9
c_arc_bulge: float = 0.18
c_arc_points: int = 24

# A kinship edge runs from where a couple married to where their child was born. It is
# drawn more quietly than a migration: descent is the background of the film, movement
# is the event in it.
c_kinship_colour: str = palette.c_descent
c_kinship_width: float = 1.3
c_kinship_draw_years: float = 2.0
c_kinship_fade_years: float = 3.0
c_kinship_alpha: float = 0.6

# A person's name stays beside them for as long as they are on the map. Reading a
# name takes a second or two, and at this film's pace an event lasts a fraction of
# one, so a name that appeared only when something happened could never be read - which
# is what the first version did.
c_name_font_size: float = 7.8
c_name_offset_points: tuple = (7.0, 3.0)
c_name_pool: int = 46
c_name_alpha: float = 0.92

# The genealogical sign sits on the event itself and is sized to be read at a glance
c_sign_font_size: float = 15.0
c_sign_pool: int = 28
c_sign_offset_points: tuple = (0.0, 9.0)

c_label_ink: str = palette.c_label_ink

# Built from the achromatic ramp in palette.py rather than a stock colormap: the
# stock ones either run too light to read on this surface or carry a hue that
# competes with the event rings.
def get_generation_colourmap():
    """
    A colormap built from the validated achromatic ramp.

    :return: matplotlib colormap
    """

    return matplotlib.colors.LinearSegmentedColormap.from_list(
        'generation', palette.c_generation_ramp)

# Landmark cities. Drawn quietly and uniformly: they orient the viewer, they are not
# the subject, and they carry no claim about how big any of them was at the time.
c_city_marker_size: float = 13.0
c_city_colour: str = '#4a5560'
c_city_font_size: float = 7.5
c_city_label_limit: int = 9
c_city_label_separation: float = 58.0

c_credit_terrain: str = 'Terrain: Natural Earth'
c_credit_borders: str = 'Boundaries: historical-basemaps (GPL-3.0)'
c_credit_geocoding: str = 'Geocoding: OpenStreetMap (ODbL)'


def get_credit_text(p_with_borders: bool) -> str:
    """
    The sources actually used in this render.

    Credit for a dataset the frame does not draw is not a courtesy, it is a false
    statement about where the picture came from, so the border attribution appears
    only when the borders do.

    :param p_with_borders:
    :return: str
    """

    v_parts = [c_credit_terrain]
    if p_with_borders:
        v_parts.append(c_credit_borders)
    v_parts.append(c_credit_geocoding)

    return '  ·  '.join(v_parts)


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
    __event_halo__ = None
    __unverified_halo__ = None
    __migration_casing__ = None
    __kinship_casing__ = None
    __migration_lines__ = None
    __year_text__ = None
    __era_text__ = None
    __status_text__ = None

    __tile_image__ = None
    __tile_extent__: list = None
    __tile_window__: tuple = None

    __kinship_edges__: list = None
    __kinship_lines__ = None

    __name_labels__: list = None
    __sign_labels__: list = None

    __city_index__ = None
    __city_scatter__ = None
    __city_labels__: list = None

    __title__: str = ''
    __subtitle__: str = ''
    __title_artists__: list = None
    __dots_per_inch__: int = c_figure_dots_per_inch
    __bitrate__: int = c_bitrate

    __generation_range__: tuple = None
    __last_log_time__: float = 0.0

    def __init__(self, p_timeline, p_camera, p_trajectory_set, p_raster_cache, p_aspect: float,
                 p_kinship_edges: list = None,
                 p_title: str = '', p_subtitle: str = '', p_city_index=None,
                 p_dots_per_inch: int = c_figure_dots_per_inch, p_bitrate: int = c_bitrate):
        self.__timeline__ = p_timeline
        self.__camera__ = p_camera
        self.__trajectories__ = p_trajectory_set
        self.__raster_cache__ = p_raster_cache
        self.__aspect__ = p_aspect
        self.__kinship_edges__ = p_kinship_edges if p_kinship_edges is not None else []
        self.__title__ = p_title
        self.__subtitle__ = p_subtitle
        self.__city_index__ = p_city_index
        self.__dots_per_inch__ = p_dots_per_inch
        self.__bitrate__ = p_bitrate
        self.__generation_range__ = p_trajectory_set.get_generation_range()

        self.__build_figure__()

    def __build_figure__(self) -> None:
        """
        Creates every artist once. Nothing is added or removed after this.

        :return: None
        """

        self.__figure__ = plt.figure(figsize=c_figure_size_inches, dpi=self.__dots_per_inch__)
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

        # Each line gets a pale casing under it, for the same reason the marks get a
        # halo: over terrain a thin coloured line loses its edge against the ground
        self.__kinship_casing__ = LineCollection(
            [], colors=c_halo_colour, linewidths=c_kinship_width + 1.1, alpha=0.38, zorder=2)
        self.__axes__.add_collection(self.__kinship_casing__)

        # Kinship sits below migration: descent is the background, movement the event
        self.__kinship_lines__ = LineCollection(
            [], colors=c_kinship_colour, linewidths=c_kinship_width, zorder=2)
        self.__axes__.add_collection(self.__kinship_lines__)

        self.__migration_casing__ = LineCollection(
            [], colors=c_halo_colour, linewidths=c_migration_width + 1.2, alpha=0.42, zorder=3)
        self.__axes__.add_collection(self.__migration_casing__)

        self.__migration_lines__ = LineCollection(
            [], colors=c_migration_colour, linewidths=c_migration_width, zorder=3)
        self.__axes__.add_collection(self.__migration_lines__)

        # Under everything the family does, so a landmark never obscures an ancestor
        self.__city_scatter__ = self.__axes__.scatter(
            [], [], s=c_city_marker_size, marker='s', facecolors=c_city_colour,
            edgecolors=c_halo_colour, linewidths=0.8, alpha=0.85, zorder=3)

        self.__city_labels__ = [
            self.__axes__.annotate(
                '', xy=(0.0, 0.0), xytext=(6, 4), textcoords='offset points',
                fontsize=c_city_font_size, color=c_city_colour, alpha=0.9,
                annotation_clip=True, zorder=3,
                path_effects=[patheffects.withStroke(linewidth=2.2, foreground=c_halo_colour)])
            for _ in range(c_city_label_limit)]
        for v_label in self.__city_labels__:
            v_label.set_visible(False)

        self.__event_halo__ = self.__axes__.scatter(
            [], [], s=[], facecolors='none', edgecolors=c_halo_colour,
            linewidths=c_halo_line_width, alpha=c_halo_alpha, zorder=4)

        self.__event_scatter__ = self.__axes__.scatter(
            [], [], s=[], facecolors='none', edgecolors=[], linewidths=1.6, zorder=5)

        self.__verified_scatter__ = self.__axes__.scatter(
            [], [], s=c_person_marker_size, c=[], cmap=get_generation_colourmap(),
            vmin=self.__generation_range__[0], vmax=self.__generation_range__[1],
            edgecolors=c_halo_colour, linewidths=1.5, zorder=6)

        self.__unverified_halo__ = self.__axes__.scatter(
            [], [], s=c_person_marker_size, facecolors='none', edgecolors=c_halo_colour,
            linewidths=c_halo_line_width, alpha=c_halo_alpha, zorder=5)

        self.__unverified_scatter__ = self.__axes__.scatter(
            [], [], s=c_person_marker_size, facecolors='none', edgecolors=[],
            linewidths=1.2, zorder=6)

        self.__year_text__ = self.__figure__.text(
            0.018, 0.94, '', fontsize=30, color=c_text_colour, weight='light', ha='left', va='top')
        self.__era_text__ = self.__figure__.text(
            0.018, 0.885, '', fontsize=11, color=c_muted_colour, ha='left', va='top')
        self.__status_text__ = self.__figure__.text(
            0.018, 0.028, '', fontsize=9, color=c_muted_colour, ha='left', va='bottom')

        # A name for every person who can be fitted, and a sign for every event that
        # is currently ringing. Both pools are created once and reused.
        self.__name_labels__ = [
            self.__axes__.annotate(
                '', xy=(0.0, 0.0), xytext=c_name_offset_points, textcoords='offset points',
                fontsize=c_name_font_size, color=c_label_ink,
                ha='left', va='center', annotation_clip=True, zorder=7,
                path_effects=[patheffects.withStroke(linewidth=2.4, foreground=c_halo_colour)])
            for _ in range(c_name_pool)]
        for v_label in self.__name_labels__:
            v_label.set_visible(False)

        self.__sign_labels__ = [
            self.__axes__.annotate(
                '', xy=(0.0, 0.0), xytext=c_sign_offset_points, textcoords='offset points',
                fontsize=c_sign_font_size, ha='center', va='center',
                annotation_clip=True, zorder=9,
                path_effects=[patheffects.withStroke(linewidth=3.0, foreground=c_halo_colour)])
            for _ in range(c_sign_pool)]
        for v_label in self.__sign_labels__:
            v_label.set_visible(False)

        self.__build_legend__()
        self.__build_title__()

        v_with_borders = (self.__raster_cache__ is not None
                          and self.__raster_cache__.is_drawing_borders())
        self.__figure__.text(
            0.982, 0.028, get_credit_text(v_with_borders), fontsize=7,
            color=c_muted_colour, ha='right', va='bottom')

    def __build_title__(self) -> None:
        """
        An opening card that fades out, so the film says what it is before it starts.

        :return: None
        """

        self.__title_artists__ = []

        if len(self.__title__) == 0:
            return

        self.__title_artists__.append(self.__figure__.text(
            0.5, 0.56, self.__title__, fontsize=34, color=c_text_colour,
            ha='center', va='bottom', weight='light', zorder=20))

        if len(self.__subtitle__) > 0:
            self.__title_artists__.append(self.__figure__.text(
                0.5, 0.50, self.__subtitle__, fontsize=13, color=c_muted_colour,
                ha='center', va='top', zorder=20))

    def __set_title__(self, p_frame: int) -> None:
        """
        Fades the opening card out over the first few seconds.

        :param p_frame:
        :return: None
        """

        if (self.__title_artists__ is None) or (len(self.__title_artists__) == 0):
            return

        v_hold = self.__timeline__.get_frames_per_second() * c_title_hold_seconds
        v_fade = self.__timeline__.get_frames_per_second() * c_title_fade_seconds

        if p_frame <= v_hold:
            v_alpha = 1.0
        elif p_frame >= v_hold + v_fade:
            v_alpha = 0.0
        else:
            v_alpha = 1.0 - (p_frame - v_hold) / v_fade

        for v_artist in self.__title_artists__:
            v_artist.set_alpha(v_alpha)
            v_artist.set_visible(v_alpha > 0.0)

    def __build_category_legend__(self) -> None:
        """
        Names what the ring colours mean.

        Identity carried by colour alone is not identity, so the film says which hue is
        a birth and which a marriage rather than leaving the viewer to infer it.

        :return: None
        """

        v_x = 0.822
        v_y = 0.235

        for v_label, v_colour in palette.c_legend_entries:
            self.__figure__.text(v_x + 0.016, v_y, v_label, fontsize=7.5,
                                 color=c_muted_colour, ha='left', va='center')
            self.__figure__.patches.append(plt.Circle(
                (v_x, v_y), radius=0.0052, transform=self.__figure__.transFigure,
                facecolor='none', edgecolor=v_colour, linewidth=1.3, zorder=10))
            v_y = v_y - 0.026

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
                      cmap=get_generation_colourmap(), aspect='auto')
        v_axes.set_xticks([])
        v_axes.set_yticks([])
        for v_spine in v_axes.spines.values():
            v_spine.set_visible(False)

        # A gradient, not a scale: thirteen generations cannot be given thirteen
        # readable steps in the lightness range that stays legible on this map, so the
        # ramp shows direction and the ends are labelled
        self.__figure__.text(0.822, 0.098, f'generation {v_low}', fontsize=7.5,
                             color=c_muted_colour, ha='left', va='bottom')
        self.__figure__.text(0.982, 0.098, f'{v_high}', fontsize=7.5,
                             color=c_muted_colour, ha='right', va='bottom')

        self.__build_category_legend__()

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

            self.__tile_image__ = v_image
            self.__tile_extent__ = list(v_tile_extent)
            self.__tile_window__ = None
            self.__current_tile__ = v_key

        self.__crop_tile_to_view__(p_extent)

        if self.__fade_counter__ > 0:
            self.__current_image__.set_alpha(1.0 - self.__fade_counter__ / c_tile_fade_frames)
            self.__fade_counter__ = self.__fade_counter__ - 1
        else:
            self.__current_image__.set_alpha(1.0)
            self.__previous_image__.set_alpha(0.0)

        return v_era

    def __crop_tile_to_view__(self, p_extent: list) -> None:
        """
        Hands matplotlib only the part of the tile that is actually on screen.

        A tile is 2600 pixels wide and the camera often shows a tenth of it, but
        matplotlib resamples whatever array it is given down to the axes size on every
        draw. Passing the whole tile therefore costs the same whether the camera is
        showing a continent or a village, and that cost dominates the frame. Slicing
        first makes the resample proportional to what is visible.

        The window is quantised so that small camera movements reuse the same slice
        instead of re-uploading the array every frame.
        """

        if self.__tile_image__ is None:
            return

        v_height, v_width = self.__tile_image__.shape[0], self.__tile_image__.shape[1]
        v_west, v_east, v_south, v_north = self.__tile_extent__

        v_span_x = max(v_east - v_west, 1e-9)
        v_span_y = max(v_north - v_south, 1e-9)

        # A margin, so a slow pan does not need a new slice every frame
        v_margin_x = (p_extent[1] - p_extent[0]) * c_crop_margin
        v_margin_y = (p_extent[3] - p_extent[2]) * c_crop_margin

        v_left = (p_extent[0] - v_margin_x - v_west) / v_span_x * v_width
        v_right = (p_extent[1] + v_margin_x - v_west) / v_span_x * v_width
        # Image rows run north to south
        v_top = (v_north - (p_extent[3] + v_margin_y)) / v_span_y * v_height
        v_bottom = (v_north - (p_extent[2] - v_margin_y)) / v_span_y * v_height

        v_left = int(max(0, min(v_width - 1, v_left)) // c_crop_quantum * c_crop_quantum)
        v_top = int(max(0, min(v_height - 1, v_top)) // c_crop_quantum * c_crop_quantum)
        v_right = int(min(v_width, (max(v_left + c_crop_quantum, v_right) // c_crop_quantum + 1) * c_crop_quantum))
        v_bottom = int(min(v_height, (max(v_top + c_crop_quantum, v_bottom) // c_crop_quantum + 1) * c_crop_quantum))

        v_window = (v_left, v_top, v_right, v_bottom)
        if v_window == self.__tile_window__:
            return

        self.__tile_window__ = v_window

        self.__current_image__.set_data(self.__tile_image__[v_top:v_bottom, v_left:v_right])
        self.__current_image__.set_extent([
            v_west + v_left / v_width * v_span_x,
            v_west + v_right / v_width * v_span_x,
            v_north - v_bottom / v_height * v_span_y,
            v_north - v_top / v_height * v_span_y])

    def draw_frame(self, p_frame: int):
        """
        Updates every artist for one frame.

        :param p_frame:
        :return: the artists, for matplotlib
        """

        v_moment = self.__timeline__.get_moment(p_frame)
        v_extent = self.__camera__.get_extent(p_frame)

        v_era = self.__update_basemap__(v_moment, v_extent)
        self.__set_cities__(v_extent)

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
        self.__set_names__(v_positions, v_moment)
        self.__set_signs__(v_moment)

        self.__year_text__.set_text(self.__timeline__.get_year_label(p_frame))
        # The era label belongs to the borders. With borders off there is no era on
        # screen to name, and printing one would claim something the frame does not show.
        self.__era_text__.set_text(f'borders as of {v_era}' if v_era > 0 else '')
        self.__status_text__.set_text(
            f'{len(v_positions)} people on the map'
            + (f'  ·  {len(v_unverified)} on unverified coordinates' if len(v_unverified) > 0 else ''))

        self.__set_title__(p_frame)
        self.__log_progress__(p_frame)

        return ((self.__current_image__, self.__previous_image__, self.__verified_scatter__,
                 self.__unverified_scatter__, self.__unverified_halo__, self.__event_scatter__,
                 self.__event_halo__, self.__migration_lines__, self.__migration_casing__,
                 self.__kinship_lines__, self.__kinship_casing__,
                 self.__city_scatter__, self.__year_text__, self.__era_text__,
                 self.__status_text__)
                + tuple(self.__city_labels__)
                + tuple(self.__name_labels__) + tuple(self.__sign_labels__))

    def __set_names__(self, p_positions: list, p_moment: float) -> None:
        """
        Puts a name beside every person there is room for.

        Placement is a fixed offset rather than a search, so a name never hops from one
        side of its dot to the other as the camera moves. Where two names would collide
        the later one is dropped: a readable subset beats an unreadable pile, and the
        people something is happening to are offered a place first.

        :param p_positions: the people currently drawn
        :param p_moment:
        :return: None
        """

        for v_label in self.__name_labels__:
            v_label.set_visible(False)

        if len(p_positions) == 0:
            return

        v_busy = {v_event['person_handle']
                  for v_event, v_freshness in self.__trajectories__.get_recent_events(
                      p_moment, signs.get_total_window_years(self.__timeline__))}

        v_extent = self.__axes__.get_xlim() + self.__axes__.get_ylim()
        v_centre_x = (v_extent[0] + v_extent[1]) / 2.0
        v_centre_y = (v_extent[2] + v_extent[3]) / 2.0

        v_ordered = sorted(
            p_positions,
            key=lambda v_position: (v_position['person_handle'] not in v_busy,
                                    abs(v_position['longitude'] - v_centre_x)
                                    + abs(v_position['latitude'] - v_centre_y)))

        v_transform = self.__axes__.transData
        v_box = self.__axes__.get_window_extent()
        v_axes_box = (v_box.x0, v_box.y0, v_box.x1, v_box.y1)
        v_scale = self.__figure__.dpi / 72.0

        v_placed = []
        v_index = 0

        for v_position in v_ordered:
            if v_index >= len(self.__name_labels__):
                break

            v_anchor = v_transform.transform((v_position['longitude'], v_position['latitude']))

            v_width, v_height = balloon_module.estimate_box(v_position['name'], c_name_font_size)
            v_width = v_width * v_scale
            v_height = v_height * v_scale

            v_left = v_anchor[0] + c_name_offset_points[0] * v_scale
            v_bottom = v_anchor[1] + c_name_offset_points[1] * v_scale - v_height / 2.0
            v_rectangle = (v_left, v_bottom, v_left + v_width, v_bottom + v_height)

            if balloon_module.get_overlap_area(v_rectangle, v_axes_box) < 0.98 * v_width * v_height:
                continue

            if any(balloon_module.get_overlap_area(v_rectangle, v_other) > 0.0 for v_other in v_placed):
                continue

            v_placed.append(v_rectangle)

            v_label = self.__name_labels__[v_index]
            v_label.set_text(v_position['name'])
            v_label.xy = (v_position['longitude'], v_position['latitude'])
            v_label.set_alpha(c_name_alpha)
            v_label.set_visible(True)
            v_index = v_index + 1

    def __set_signs__(self, p_moment: float) -> None:
        """
        Marks each event with its genealogical sign.

        :param p_moment:
        :return: None
        """

        for v_label in self.__sign_labels__:
            v_label.set_visible(False)

        v_window = signs.get_total_window_years(self.__timeline__)
        v_index = 0

        for v_event, v_freshness in self.__trajectories__.get_recent_events(p_moment, v_window):
            if v_index >= len(self.__sign_labels__):
                break

            v_sign = signs.get_sign(v_event['event_type'])
            if len(v_sign) == 0:
                continue

            v_alpha = signs.get_alpha(p_moment - v_event['moment'], self.__timeline__)
            if v_alpha <= 0.0:
                continue

            v_label = self.__sign_labels__[v_index]
            v_label.set_text(v_sign)
            v_label.xy = (v_event['longitude'], v_event['latitude'])
            v_label.set_color(palette.get_category_colour(v_event['category']))
            v_label.set_alpha(v_alpha)
            v_label.set_visible(True)
            v_index = v_index + 1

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
        self.__kinship_casing__.set_segments(v_segments)
        if len(v_colours) > 0:
            self.__kinship_lines__.set_colors(v_colours)

    def __set_cities__(self, p_extent: list) -> None:
        """
        Places the landmark cities currently in view.

        Markers for all of them, names for as many as fit without crowding. The names
        are the point - a dot on its own orients nobody - so the limit is on labels
        rather than on markers.

        :param p_extent: [west, east, south, north]
        :return: None
        """

        if self.__city_index__ is None:
            return

        v_visible = self.__city_index__.get_visible(p_extent)

        for v_label in self.__city_labels__:
            v_label.set_visible(False)

        if len(v_visible) == 0:
            self.__city_scatter__.set_offsets(numpy.empty((0, 2)))
            return

        self.__city_scatter__.set_offsets(
            numpy.array([[v_city['longitude'], v_city['latitude']] for v_city in v_visible]))

        v_transform = self.__axes__.transData
        v_placed = []
        v_index = 0

        for v_city in v_visible:
            if v_index >= len(self.__city_labels__):
                break

            v_point = v_transform.transform((v_city['longitude'], v_city['latitude']))

            v_crowded = any(abs(v_point[0] - v_other[0]) < c_city_label_separation
                            and abs(v_point[1] - v_other[1]) < c_city_label_separation * 0.45
                            for v_other in v_placed)
            if v_crowded:
                continue

            v_placed.append(v_point)

            v_label = self.__city_labels__[v_index]
            v_label.set_text(v_city['name'])
            v_label.xy = (v_city['longitude'], v_city['latitude'])
            v_label.set_visible(True)
            v_index = v_index + 1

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
            else:
                self.__unverified_halo__.set_offsets(numpy.empty((0, 2)))
            return

        v_offsets = numpy.array([[v_position['longitude'], v_position['latitude']]
                                 for v_position in p_positions])
        p_scatter.set_offsets(v_offsets)

        v_generations = numpy.array([v_position['generation'] for v_position in p_positions], dtype=float)

        if p_filled:
            p_scatter.set_array(v_generations)
        else:
            v_colourmap = get_generation_colourmap()
            v_low, v_high = self.__generation_range__
            v_span = max(v_high - v_low, 1)
            p_scatter.set_edgecolors([v_colourmap((v_generation - v_low) / v_span)
                                      for v_generation in v_generations])
            self.__unverified_halo__.set_offsets(v_offsets)

    def __set_events__(self, p_moment: float) -> None:
        """
        Draws each recent event as a ring that expands and fades.

        :param p_moment:
        :return: None
        """

        v_recent = self.__trajectories__.get_recent_events(p_moment, c_event_window_years)

        if len(v_recent) == 0:
            for v_artist in (self.__event_scatter__, self.__event_halo__):
                v_artist.set_offsets(numpy.empty((0, 2)))
                v_artist.set_sizes(numpy.array([]))
            self.__event_scatter__.set_edgecolors(numpy.empty((0, 4)))
            return

        v_offsets = []
        v_sizes = []
        v_colours = []

        for v_event, v_freshness in v_recent:
            v_offsets.append([v_event['longitude'], v_event['latitude']])
            v_sizes.append(c_event_ring_base + c_event_ring_growth * (1.0 - v_freshness))

            v_colour = matplotlib.colors.to_rgba(palette.get_category_colour(v_event['category']))
            v_colours.append((v_colour[0], v_colour[1], v_colour[2], v_freshness))

        self.__event_scatter__.set_offsets(numpy.array(v_offsets))
        self.__event_scatter__.set_sizes(numpy.array(v_sizes))
        self.__event_scatter__.set_edgecolors(v_colours)

        # The halo fades with the ring it sits under. Its alpha has to ride in the
        # colours: a scatter takes either one colour and one alpha, or as many of each,
        # and a single white with many alphas is neither.
        self.__event_halo__.set_offsets(numpy.array(v_offsets))
        self.__event_halo__.set_sizes(numpy.array(v_sizes))
        self.__event_halo__.set_edgecolors(
            [(1.0, 1.0, 1.0, v_colour[3] * c_halo_alpha) for v_colour in v_colours])

    def __set_migrations__(self, p_moment: float) -> None:
        """
        Draws the moves currently under way.

        :param p_moment:
        :return: None
        """

        v_active = self.__trajectories__.get_active_migrations(p_moment)

        if len(v_active) == 0:
            self.__migration_lines__.set_segments([])
            self.__migration_casing__.set_segments([])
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
        self.__migration_casing__.set_segments(v_segments)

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
            fps=v_frames_per_second, bitrate=self.__bitrate__,
            metadata={'title': 'GenealogyChart', 'comment': 'Boundaries: historical-basemaps (GPL-3.0). '
                                                            'Physical geography: Natural Earth.'})

        v_started = time.monotonic()
        v_animation.save(str(p_path), writer=v_writer, dpi=self.__dots_per_inch__)
        plt.close(self.__figure__)

        logging.info(f'Wrote {p_path} in {time.monotonic() - v_started:.0f} seconds')

        return str(p_path)


def render_animation(p_timeline, p_camera, p_trajectory_set, p_raster_cache,
                     p_output_path: str, p_filename: str = 'chart.mp4',
                     p_kinship_edges: list = None,
                     p_title: str = '', p_subtitle: str = '', p_city_index=None,
                     p_dots_per_inch: int = c_figure_dots_per_inch,
                     p_bitrate: int = c_bitrate) -> str:
    """
    Convenience entry point.

    :param p_timeline:
    :param p_camera:
    :param p_trajectory_set:
    :param p_raster_cache:
    :param p_output_path:
    :param p_filename:
    :param p_kinship_edges: list of KinshipEdge, or None for no descent lines
    :return: the file written
    """

    v_aspect = c_figure_size_inches[0] / c_figure_size_inches[1]

    v_animator = Animator(
        p_timeline=p_timeline, p_camera=p_camera, p_trajectory_set=p_trajectory_set,
        p_raster_cache=p_raster_cache, p_aspect=v_aspect,
        p_kinship_edges=p_kinship_edges,
        p_title=p_title, p_subtitle=p_subtitle, p_city_index=p_city_index,
        p_dots_per_inch=p_dots_per_inch, p_bitrate=p_bitrate)

    return v_animator.write(str(Path(p_output_path).joinpath(p_filename)))

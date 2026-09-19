import logging
import math

import numpy

# A lone emigrant must not drag the view out to a world map, so the frame is fitted to
# the bulk of the family and outliers are left off the edge
c_clip_percentile: float = 8.0

c_padding_fraction: float = 0.35
c_minimum_width_degrees: float = 0.6
c_maximum_width_degrees: float = 300.0

# Events pull harder than mere presence: something happening is what the viewer should
# be looking at
c_event_weight: float = 4.0
c_presence_weight: float = 1.0
c_event_window_years: float = 3.0

# Smoothing time constant, in years of story time. Larger is calmer and lazier to
# follow the action; smaller chases every birth. Raised from 6 to 10 after watching
# the film: at 6 the zoom visibly hunts.
c_smoothing_years: float = 10.0

# How far the smoothed centre may sit from the framing the fit asked for, as a
# fraction of the width being shown
c_centre_leash: float = 0.40

# The most the view may be widened, as a multiple of what the smoothing chose, to hold
# the framing the fit asked for
c_widen_limit: float = 3.0

# How hard to smooth the width floor relative to the camera itself. Below 1 is slower
# and calmer than the camera, which is what a floor should be.
c_floor_smoothing: float = 0.35

# Zoom is smoothed as a logarithm so that zooming in and out are equally quick; in
# linear space a zoom-out would always look faster than the zoom-in that preceded it.
c_minimum_latitude: float = -85.0
c_maximum_latitude: float = 85.0


def weighted_percentile(p_values, p_weights, p_percentile: float) -> float:
    """
    The value below which a given share of the weight falls.

    numpy.percentile cannot weight, and the whole point here is that an event matters
    more than a person standing still.

    :param p_values:
    :param p_weights:
    :param p_percentile: 0..100
    :return: float
    """

    v_values = numpy.asarray(p_values, dtype=float)
    v_weights = numpy.asarray(p_weights, dtype=float)

    v_order = numpy.argsort(v_values)
    v_values = v_values[v_order]
    v_weights = v_weights[v_order]

    v_cumulative = numpy.cumsum(v_weights)
    if v_cumulative[-1] <= 0.0:
        return float(v_values[0])

    v_target = p_percentile / 100.0 * v_cumulative[-1]

    return float(numpy.interp(v_target, v_cumulative, v_values))


def smooth_forward_backward(p_series, p_alpha: float):
    """
    An exponential moving average run forwards and then backwards.

    Running it both ways cancels the lag a single pass introduces. A one-way filter
    would leave the camera permanently trailing the family it is following.

    :param p_series:
    :param p_alpha: 0..1, larger follows the input more closely
    :return: numpy array
    """

    v_values = numpy.asarray(p_series, dtype=float)

    if len(v_values) == 0:
        return v_values

    v_forward = numpy.empty_like(v_values)
    v_state = v_values[0]
    for v_index, v_value in enumerate(v_values):
        v_state = v_state + p_alpha * (v_value - v_state)
        v_forward[v_index] = v_state

    v_backward = numpy.empty_like(v_forward)
    v_state = v_forward[-1]
    for v_index in range(len(v_forward) - 1, -1, -1):
        v_state = v_state + p_alpha * (v_forward[v_index] - v_state)
        v_backward[v_index] = v_state

    return v_backward


class Camera:
    """
    Where the view is pointing, for every frame, decided before a single frame is drawn.

    Computing the whole path up front is what makes smoothing possible at all: a filter
    needs to see the future as well as the past, and a camera that only reacts to what
    has already happened lurches. Two passes therefore: fit a raw frame to each moment,
    then smooth the entire series.
    """

    __extents__: list = None
    __aspect__: float = None

    def __init__(self, p_timeline, p_trajectory_set, p_aspect: float,
                 p_smoothing_years: float = c_smoothing_years):
        self.__aspect__ = p_aspect
        self.__build__(p_timeline, p_trajectory_set, p_smoothing_years)

    def __build__(self, p_timeline, p_trajectory_set, p_smoothing_years: float) -> None:
        """
        :param p_timeline: Timeline
        :param p_trajectory_set: TrajectorySet
        :param p_smoothing_years:
        :return: None
        """

        v_centres_x = []
        v_centres_y = []
        v_widths = []

        v_previous = None

        for v_moment in p_timeline.get_moments():
            v_frame = self.__fit_frame__(v_moment, p_trajectory_set)

            if v_frame is None:
                # Nothing to look at: hold the last framing rather than cutting away
                v_frame = v_previous if v_previous is not None else (5.0, 51.5, 8.0)

            v_previous = v_frame
            v_centres_x.append(v_frame[0])
            v_centres_y.append(v_frame[1])
            v_widths.append(v_frame[2])

        v_frames_per_year = p_timeline.get_frames_per_year()
        v_tau = max(p_smoothing_years * v_frames_per_year, 1.0)
        v_alpha = 1.0 - math.exp(-1.0 / v_tau)

        v_smooth_x = smooth_forward_backward(v_centres_x, v_alpha)
        v_smooth_y = smooth_forward_backward(v_centres_y, v_alpha)
        v_smooth_width = numpy.exp(smooth_forward_backward(numpy.log(v_widths), v_alpha))

        # Never show less than the fit asked for. Smoothing can narrow the view below
        # the framing that was needed, and when only a handful of people are alive and
        # they sit a degree or two apart - which is exactly what happens in 1586-95,
        # 1949 and 1998-2000 in this tree - a narrowed frame lands between them and
        # shows nobody. The raw width is already percentile-clipped, so taking the
        # maximum is bounded: it cannot run away to a world map the way an unbounded
        # containment rule did, which pushed the median width from 8 to 13 degrees and
        # the maximum to 233.
        # Capped, because the fit legitimately asks for a hemisphere once a branch
        # emigrates, and snapping the whole film open to hold a few distant emigrants
        # costs more than leaving them off the edge - which is what the percentile clip
        # decided in the first place.
        # The floor has to be smoothed before it is applied. Taking it straight from
        # the per-frame fit hands the raw jitter back to the camera: a person appearing
        # or dying changes the fitted width by a step, and the floor turns every one of
        # those steps into a visible jerk. Measured before this was done, the zoom
        # changed by up to 109% in a single frame and reversed direction on 16% of them.
        v_floor_source = numpy.exp(smooth_forward_backward(
            numpy.log(numpy.asarray(v_widths, dtype=float)), v_alpha * c_floor_smoothing))

        v_floor = numpy.minimum(v_floor_source, v_smooth_width * c_widen_limit)

        v_smooth_width = numpy.maximum(v_smooth_width, v_floor)
        v_smooth_width = numpy.exp(smooth_forward_backward(numpy.log(v_smooth_width), v_alpha))
        v_smooth_width = numpy.maximum(v_smooth_width, v_floor)

        v_smooth_x, v_smooth_y = self.__leash_centres__(
            v_smooth_x, v_smooth_y, v_centres_x, v_centres_y, v_smooth_width)

        # Leashing puts small kinks in the path, so give it one light pass back - and
        # then leash again, because that pass is free to undo the constraint it was
        # just given. Smoothing last was the whole reason a residual 3% of frames still
        # came up empty after the first attempt at this.
        v_smooth_x = smooth_forward_backward(v_smooth_x, min(v_alpha * 4.0, 1.0))
        v_smooth_y = smooth_forward_backward(v_smooth_y, min(v_alpha * 4.0, 1.0))

        v_smooth_x, v_smooth_y = self.__leash_centres__(
            v_smooth_x, v_smooth_y, v_centres_x, v_centres_y, v_smooth_width)

        self.__extents__ = [self.__to_extent__(v_x, v_y, v_width)
                            for v_x, v_y, v_width in zip(v_smooth_x, v_smooth_y, v_smooth_width)]

        logging.info(f'Camera: {len(self.__extents__)} frames, '
                     f'width {min(v_smooth_width):.2f}..{max(v_smooth_width):.2f} degrees, '
                     f'smoothing {p_smoothing_years:g} years')

    def __leash_centres__(self, p_smooth_x, p_smooth_y, p_raw_x, p_raw_y, p_shown_width):
        """
        Stops the smoothed camera from drifting somewhere nobody is.

        Smoothing is what keeps the camera from lurching, but over a long move it lets
        the view settle between two clusters and show empty country: measured on this
        tree, 7% of frames contained not one living person.

        The first attempt widened the view until it contained the framing the fit asked
        for. That worked - no empty frames at all - but it pushed the median width from
        6 to 13 degrees and, once a branch emigrated, to 233 degrees, which is most of
        the planet. Zooming out to hold an outlier is exactly what the percentile clip
        exists to prevent, so the target was wrong: the camera does not owe the viewer
        every person, it owes them the bulk of the family.

        So the centre is leashed instead. It may lag the raw fit, but never by more than
        a fraction of the width being shown, which is what keeps the subject on screen
        while leaving the zoom alone.

        :param p_smooth_x: smoothed centre longitudes, modified in place
        :param p_smooth_y: smoothed centre latitudes, modified in place
        :param p_raw_x: unsmoothed centre longitudes
        :param p_raw_y: unsmoothed centre latitudes
        :param p_shown_width: the width actually being displayed, which is what the
            leash has to be measured against. Measuring it against the *raw* width
            instead leaves 3% of frames empty whenever the view is zoomed in much
            tighter than the fit asked for: the centre stays within its allowance and
            the subject is still off the edge of a narrower frame.
        :return: (longitudes, latitudes)
        """

        v_x = numpy.array(p_smooth_x, dtype=float)
        v_y = numpy.array(p_smooth_y, dtype=float)

        for v_index in range(len(v_x)):
            v_convergence = max(math.cos(math.radians(v_y[v_index])), 0.05)
            v_leash_x = p_shown_width[v_index] * c_centre_leash
            v_leash_y = (p_shown_width[v_index] * v_convergence / self.__aspect__) * c_centre_leash

            v_x[v_index] = min(max(v_x[v_index], p_raw_x[v_index] - v_leash_x),
                               p_raw_x[v_index] + v_leash_x)
            v_y[v_index] = min(max(v_y[v_index], p_raw_y[v_index] - v_leash_y),
                               p_raw_y[v_index] + v_leash_y)

        return v_x, v_y

    @staticmethod
    def __gather__(p_moment: float, p_trajectory_set) -> tuple:
        """
        The points the camera should try to hold, and how much each one counts.

        :param p_moment:
        :param p_trajectory_set:
        :return: (longitudes, latitudes, weights)
        """

        v_longitudes = []
        v_latitudes = []
        v_weights = []

        for v_position in p_trajectory_set.get_positions(p_moment):
            v_longitudes.append(v_position['longitude'])
            v_latitudes.append(v_position['latitude'])
            v_weights.append(c_presence_weight)

        for v_event, v_freshness in p_trajectory_set.get_recent_events(p_moment, c_event_window_years):
            v_longitudes.append(v_event['longitude'])
            v_latitudes.append(v_event['latitude'])
            v_weights.append(c_event_weight * v_freshness)

        return v_longitudes, v_latitudes, v_weights

    def __fit_frame__(self, p_moment: float, p_trajectory_set) -> tuple | None:
        """
        The unsmoothed framing for one moment.

        :param p_moment:
        :param p_trajectory_set:
        :return: (centre longitude, centre latitude, width in degrees), or None
        """

        v_longitudes, v_latitudes, v_weights = self.__gather__(p_moment, p_trajectory_set)

        if len(v_longitudes) == 0:
            return None

        if len(v_longitudes) == 1:
            return v_longitudes[0], v_latitudes[0], c_minimum_width_degrees

        v_west = weighted_percentile(v_longitudes, v_weights, c_clip_percentile)
        v_east = weighted_percentile(v_longitudes, v_weights, 100.0 - c_clip_percentile)
        v_south = weighted_percentile(v_latitudes, v_weights, c_clip_percentile)
        v_north = weighted_percentile(v_latitudes, v_weights, 100.0 - c_clip_percentile)

        v_centre_x = (v_west + v_east) / 2.0
        v_centre_y = (v_south + v_north) / 2.0

        # Compare the two spans in projected terms before deciding which one sets the
        # width, since a degree of longitude is shorter than a degree of latitude here
        v_convergence = max(math.cos(math.radians(v_centre_y)), 0.05)

        v_width = (v_east - v_west) * (1.0 + c_padding_fraction)
        v_height = (v_north - v_south) * (1.0 + c_padding_fraction)
        v_width_from_height = v_height * self.__aspect__ / v_convergence

        v_width = max(v_width, v_width_from_height, c_minimum_width_degrees)
        v_width = min(v_width, c_maximum_width_degrees)

        return v_centre_x, v_centre_y, v_width

    def __to_extent__(self, p_centre_x: float, p_centre_y: float, p_width: float) -> list:
        """
        :param p_centre_x:
        :param p_centre_y:
        :param p_width:
        :return: [west, east, south, north]
        """

        v_convergence = max(math.cos(math.radians(p_centre_y)), 0.05)
        v_height = p_width * v_convergence / self.__aspect__

        v_south = max(p_centre_y - v_height / 2.0, c_minimum_latitude)
        v_north = min(p_centre_y + v_height / 2.0, c_maximum_latitude)

        return [p_centre_x - p_width / 2.0, p_centre_x + p_width / 2.0, v_south, v_north]

    def get_extent(self, p_frame: int) -> list:
        """
        :param p_frame:
        :return: [west, east, south, north]
        """

        return self.__extents__[min(max(p_frame, 0), len(self.__extents__) - 1)]

    def get_extents(self) -> list:
        """
        :return: list of extents, one per frame
        """

        return self.__extents__

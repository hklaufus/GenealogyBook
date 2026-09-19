import math

# A balloon appears slightly before its date, holds, then fades. Appearing early gives
# the eye time to arrive before the event rings out.
c_appear_before_years: float = 0.5
c_hold_years: float = 1.8
c_fade_years: float = 1.2

# At most this many labels at once. A plague year or a large sibship would otherwise
# turn the map into a wall of text.
c_maximum_concurrent: int = 6

# Candidate directions for a label, as (dx, dy) in points from its anchor
c_offset_radius_points: float = 26.0
c_offset_directions: int = 8

# A second ring of candidate positions, offset half a step round, for when several
# labels share one anchor
c_offset_rings: int = 2
c_ring_spacing: float = 0.85

# How much worse it is to fall outside the frame than to overlap the same area
c_outside_weight: float = 4.0

# A label keeps its current direction unless another is clearly better. Without this
# hysteresis labels flip from side to side as the camera moves, which is far more
# distracting than a slightly crowded label.
c_direction_hysteresis: float = 0.35


def get_candidate_offsets() -> list:
    """
    The eight positions a label may take around its anchor.

    :return: list of (dx, dy) in points
    """

    v_offsets = []

    for v_index in range(c_offset_directions):
        v_angle = 2.0 * math.pi * v_index / c_offset_directions
        v_offsets.append((c_offset_radius_points * math.cos(v_angle),
                          c_offset_radius_points * math.sin(v_angle)))

    return v_offsets


class Balloon:
    """One label, with the window during which it is on screen."""

    __event__: dict = None
    __slot__: int = None
    __appear__: float = None
    __hold_until__: float = None
    __disappear__: float = None

    def __init__(self, p_event: dict, p_slot: int):
        self.__event__ = p_event
        self.__slot__ = p_slot
        self.__appear__ = p_event['moment'] - c_appear_before_years
        self.__hold_until__ = p_event['moment'] + c_hold_years
        self.__disappear__ = self.__hold_until__ + c_fade_years

    def get_alpha(self, p_moment: float) -> float:
        """
        How visible the label is at a given moment.

        :param p_moment:
        :return: float, 0..1
        """

        if (p_moment < self.__appear__) or (p_moment >= self.__disappear__):
            return 0.0

        if p_moment < self.__event__['moment']:
            # Fading in ahead of the event
            return (p_moment - self.__appear__) / c_appear_before_years

        if p_moment <= self.__hold_until__:
            return 1.0

        return 1.0 - (p_moment - self.__hold_until__) / c_fade_years


class BalloonSchedule:
    """
    Decides in advance which events get a label and when.

    Choosing per frame would make labels flicker: an event that loses a contest one
    frame and wins it the next would blink. Instead every balloon is assigned a slot
    for its whole lifetime before rendering starts, so once a label appears it stays
    until it fades.

    Events that cannot get a slot lose only their *label*. Their ring still rings at
    the right place and the right time, so nothing about where or when is lost - which
    is why dropping them is preferable to holding them back until a slot frees up, as
    that would show the label at a date the event did not happen.
    """

    __balloons__: list = None
    __dropped__: int = 0

    def __init__(self, p_events: list, p_maximum_concurrent: int = c_maximum_concurrent):
        self.__balloons__ = []
        self.__dropped__ = 0

        # Earliest first; where two events start together the one closest to the start
        # person wins the slot, since that is whose story this is
        v_ordered = sorted(p_events, key=lambda v_event: (v_event['moment'], v_event['generation']))

        v_slot_free_from = [float('-inf')] * p_maximum_concurrent

        for v_event in v_ordered:
            v_balloon = Balloon(v_event, p_slot=0)

            v_slot = None
            for v_index, v_free_from in enumerate(v_slot_free_from):
                if v_free_from <= v_balloon.__appear__:
                    v_slot = v_index
                    break

            if v_slot is None:
                self.__dropped__ = self.__dropped__ + 1
                continue

            v_balloon.__slot__ = v_slot
            v_slot_free_from[v_slot] = v_balloon.__disappear__
            self.__balloons__.append(v_balloon)

        self.__balloons__.sort(key=lambda v_balloon: v_balloon.__appear__)

    def __len__(self) -> int:
        return len(self.__balloons__)

    def get_active(self, p_moment: float) -> list:
        """
        The labels on screen at a given moment.

        :param p_moment:
        :return: list of (Balloon, alpha)
        """

        v_active = []

        for v_balloon in self.__balloons__:
            if v_balloon.__appear__ > p_moment:
                break

            if p_moment < v_balloon.__disappear__:
                v_alpha = v_balloon.get_alpha(p_moment)
                if v_alpha > 0.0:
                    v_active.append((v_balloon, v_alpha))

        return v_active

    def get_dropped_count(self) -> int:
        """
        How many events never got a label because every slot was busy.

        :return: int
        """

        return self.__dropped__


def estimate_box(p_text: str, p_font_size: float) -> tuple:
    """
    Roughly how large a label will be, in points.

    matplotlib can measure text exactly, but only by rendering it, and doing that for
    eight candidate positions per label per frame would cost more than the whole rest
    of the frame. An estimate from the character count is plenty: it only has to be
    good enough to keep two boxes apart.

    :param p_text:
    :param p_font_size:
    :return: (width, height) in points
    """

    return (0.54 * p_font_size * max(len(p_text), 1) + 9.0, p_font_size * 1.7 + 5.0)


def get_overlap_area(p_first: tuple, p_second: tuple) -> float:
    """
    Area shared by two rectangles.

    :param p_first: (x0, y0, x1, y1)
    :param p_second: (x0, y0, x1, y1)
    :return: float
    """

    v_width = min(p_first[2], p_second[2]) - max(p_first[0], p_second[0])
    v_height = min(p_first[3], p_second[3]) - max(p_first[1], p_second[1])

    if (v_width <= 0.0) or (v_height <= 0.0):
        return 0.0

    return v_width * v_height


def choose_placement(p_anchor: tuple, p_text: str, p_other_anchors: list, p_placed_boxes: list,
                     p_axes_box: tuple, p_previous_offset: tuple = None,
                     p_font_size: float = 8.5, p_pixels_per_point: float = 1.0) -> tuple:
    """
    Picks where a label should sit relative to its anchor.

    Scores the eight candidate positions as *rectangles*, not as points. Comparing
    anchor positions alone is not enough: two labels can be offset in different
    directions and still overlap completely, because a name is far wider than the gap
    between two candidate positions.

    :param p_anchor: (x, y) of the anchor in display coordinates
    :param p_text: the label, whose length decides how wide the box is
    :param p_other_anchors: display coordinates of the other points on screen
    :param p_placed_boxes: rectangles of labels already positioned this frame
    :param p_axes_box: (x0, y0, x1, y1) of the drawing area in display coordinates
    :param p_previous_offset: the offset this label used last frame, if any
    :param p_font_size:
    :param p_pixels_per_point: display pixels per typographic point, i.e. dpi / 72.
        Anchors and the frame arrive in pixels while font sizes and offsets are in
        points, and comparing the two directly understates every box by that factor.
    :return: ((dx, dy) in points, the rectangle it will occupy, in pixels)
    """

    v_width_points, v_height_points = estimate_box(p_text, p_font_size)

    v_width = v_width_points * p_pixels_per_point
    v_height = v_height_points * p_pixels_per_point
    v_area = max(v_width * v_height, 1.0)

    # Push the box out far enough that it clears its own anchor and marker. A second,
    # wider ring matters when several events share one place - a whole family baptised
    # in the same village - because only about four long labels fit on one ring.
    v_base_radius_points = c_offset_radius_points + 0.35 * max(v_width_points, v_height_points)

    v_best = None
    v_best_score = None
    v_best_box = None

    for v_ring in range(c_offset_rings):
        v_radius_points = v_base_radius_points * (1.0 + v_ring * c_ring_spacing)

        for v_index in range(c_offset_directions):
            v_angle = 2.0 * math.pi * (v_index + 0.5 * v_ring) / c_offset_directions

            # The offset is returned in points, because that is what matplotlib's
            # 'offset points' wants; the box is built in pixels, to match the anchor
            v_offset = (v_radius_points * math.cos(v_angle), v_radius_points * math.sin(v_angle))

            v_centre_x = p_anchor[0] + v_offset[0] * p_pixels_per_point
            v_centre_y = p_anchor[1] + v_offset[1] * p_pixels_per_point
            v_box = (v_centre_x - v_width / 2.0, v_centre_y - v_height / 2.0,
                     v_centre_x + v_width / 2.0, v_centre_y + v_height / 2.0)

            v_score = 0.0

            # Everything below is measured as a fraction of this label's own area, so
            # that overlapping and overflowing are compared in the same units. An
            # earlier version weighed an overlap *area* against an overflow *distance*,
            # which made overflowing always look cheaper and pushed labels off the edge.
            for v_placed in p_placed_boxes:
                v_score = v_score + get_overlap_area(v_box, v_placed) / v_area

            # Falling outside the frame costs several times what overlapping costs: a
            # label that covers another is still readable, one that is cut off is not
            v_inside = get_overlap_area(v_box, p_axes_box)
            v_score = v_score + c_outside_weight * (v_area - v_inside) / v_area

            # Sitting on top of a person is bad, but less bad than either
            for v_other in p_other_anchors:
                if (v_box[0] < v_other[0] < v_box[2]) and (v_box[1] < v_other[1] < v_box[3]):
                    v_score = v_score + 0.25

            # Prefer the inner ring, all else being equal
            v_score = v_score + v_ring * 0.15

            if (p_previous_offset is not None) and (abs(v_offset[0] - p_previous_offset[0]) < 1e-6) \
                    and (abs(v_offset[1] - p_previous_offset[1]) < 1e-6):
                v_score = v_score - c_direction_hysteresis

            if (v_best_score is None) or (v_score < v_best_score):
                v_best_score = v_score
                v_best = v_offset
                v_best_box = v_box

    return v_best, v_best_box

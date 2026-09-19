"""Geometry for placing text labels on the map.

This module used to schedule text balloons for events, with slots, hysteresis and an
eight-way placement search. That whole apparatus is gone: events are now marked with
the conventional genealogical signs, which need no room to speak of, and the text on
the map is a person's name sitting quietly beside them. What survives is the box
arithmetic that name placement still needs.
"""

import math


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

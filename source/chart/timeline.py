import datetime

from . import extract

c_default_frames_per_year: int = 4
c_default_frames_per_second: int = 25

c_days_per_year: float = 365.25


def date_to_decimal_year(p_date: datetime.date, p_precision: str) -> float | None:
    """
    Turns a Gramps date into a position on a continuous time axis.

    A date known only to the year is placed mid-year rather than on 1 January. Gramps
    stores an unknown day or month as zero, and date.Date fills those with 1, so taking
    them literally would pile every vague date onto New Year's Day and make the film
    twitch once a year.

    :param p_date:
    :param p_precision: one of extract.c_precision_*
    :return: float, or None when there is no usable date
    """

    if (p_date is None) or (p_precision == extract.c_precision_none):
        return None

    if p_precision == extract.c_precision_year:
        return p_date.year + 0.5

    if p_precision == extract.c_precision_month:
        return p_date.year + (p_date.month - 1) / 12.0 + 1.0 / 24.0

    v_day_of_year = p_date.timetuple().tm_yday

    return p_date.year + (v_day_of_year - 1) / c_days_per_year


def get_moment(p_row: dict) -> float | None:
    """
    When a fact happened, as a decimal year.

    For a range or a span the midpoint is used, which is what date.Date.get_mid_date
    already does for the book's timelines.

    :param p_row: a fact row
    :return: float, or None
    """

    v_start = date_to_decimal_year(p_row['date_start'], p_row['date_precision'])

    if v_start is None:
        return None

    v_end = date_to_decimal_year(p_row['date_end'], p_row['date_precision'])
    if v_end is None:
        return v_start

    return (v_start + v_end) / 2.0


class Timeline:
    """
    The film's clock.

    One frame every few months of history, so four and a half centuries fit into about
    a minute without the camera lurching between years.
    """

    __first_year__: float = None
    __last_year__: float = None
    __frames_per_year__: int = c_default_frames_per_year
    __frames_per_second__: int = c_default_frames_per_second
    __moments__: list = None

    def __init__(self, p_fact_table, p_frames_per_year: int = c_default_frames_per_year,
                 p_frames_per_second: int = c_default_frames_per_second,
                 p_from_year: int = None, p_to_year: int = None):
        self.__frames_per_year__ = max(1, p_frames_per_year)
        self.__frames_per_second__ = max(1, p_frames_per_second)

        v_first, v_last = p_fact_table.get_year_range()

        self.__first_year__ = float(p_from_year) if p_from_year is not None else float(v_first)
        self.__last_year__ = float(p_to_year) if p_to_year is not None else float(v_last + 1)

        if self.__last_year__ <= self.__first_year__:
            self.__last_year__ = self.__first_year__ + 1.0

        v_count = int(round((self.__last_year__ - self.__first_year__) * self.__frames_per_year__))
        v_step = 1.0 / self.__frames_per_year__

        self.__moments__ = [self.__first_year__ + v_index * v_step for v_index in range(v_count)]

    def __len__(self) -> int:
        return len(self.__moments__)

    def get_moments(self) -> list:
        """
        :return: list[float], the decimal year of every frame
        """

        return self.__moments__

    def get_moment(self, p_frame: int) -> float:
        """
        :param p_frame:
        :return: float
        """

        return self.__moments__[min(max(p_frame, 0), len(self.__moments__) - 1)]

    def get_frames_per_year(self) -> int:
        """
        :return: int
        """

        return self.__frames_per_year__

    def get_frames_per_second(self) -> int:
        """
        :return: int
        """

        return self.__frames_per_second__

    def get_duration_seconds(self) -> float:
        """
        :return: float
        """

        return len(self.__moments__) / self.__frames_per_second__

    def get_year_label(self, p_frame: int) -> str:
        """
        The year to print on the frame.

        :param p_frame:
        :return: str
        """

        return str(int(self.get_moment(p_frame)))

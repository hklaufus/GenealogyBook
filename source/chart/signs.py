import gramps_db

# The genealogical signs, as they are conventionally written in Dutch and German
# family records. They say the same thing as "Geboorte Jan Voorbeeld" in one character,
# which is what makes them usable on a moving map: a name takes seconds to read and a
# sign takes none, so the name can stay put beside its person and the sign can come
# and go with the event.
c_event_signs: dict = {
    gramps_db.c_event_birth: '✳',              # born
    gramps_db.c_event_baptism: '~',                 # baptised
    gramps_db.c_event_christening: '~',
    gramps_db.c_event_adult_christening: '~',

    gramps_db.c_event_marriage: '⚭',           # married
    gramps_db.c_event_alternate_marriage: '⚭',
    gramps_db.c_event_marriage_banns: '⚭',
    gramps_db.c_event_marriage_contract: '⚭',
    gramps_db.c_event_marriage_license: '⚭',
    gramps_db.c_event_marriage_settlement: '⚭',
    gramps_db.c_event_engagement: '⚭',

    gramps_db.c_event_divorce: '⚮',            # divorced
    gramps_db.c_event_divorce_filing: '⚮',
    gramps_db.c_event_annulment: '⚮',

    gramps_db.c_event_death: '†',              # died
    gramps_db.c_event_burial: '⚰',             # buried
    gramps_db.c_event_cremation: '⚱'}          # cremated

# Events with no conventional sign still ring, they just are not lettered. Inventing a
# glyph for "occupation" would teach the viewer a private code.
c_default_sign: str = ''

# How long a sign is on screen, in seconds of film rather than years of history. This
# is the bug the first version had: the timings were written in story years, and at
# four frames a year and twenty-five frames a second a year lasts 0.16 seconds, so a
# label that held for "1.8 years" was gone in under half a second.
c_appear_seconds: float = 0.3
c_hold_seconds: float = 1.6
c_fade_seconds: float = 0.9


def get_sign(p_event_type: int) -> str:
    """
    The genealogical sign for an event type.

    :param p_event_type:
    :return: str, empty when the event has no conventional sign
    """

    return c_event_signs.get(p_event_type, c_default_sign)


def seconds_to_years(p_seconds: float, p_timeline) -> float:
    """
    Converts a duration on screen into a span of story time.

    :param p_seconds:
    :param p_timeline: Timeline
    :return: float, in years
    """

    return p_seconds * p_timeline.get_frames_per_second() / p_timeline.get_frames_per_year()


def get_total_window_years(p_timeline) -> float:
    """
    The whole life of a sign, in story years.

    :param p_timeline: Timeline
    :return: float
    """

    return seconds_to_years(c_appear_seconds + c_hold_seconds + c_fade_seconds, p_timeline)


def get_alpha(p_age_years: float, p_timeline) -> float:
    """
    How visible a sign is, given how long ago its event happened.

    :param p_age_years: story years since the event
    :param p_timeline: Timeline
    :return: float, 0..1
    """

    v_appear = seconds_to_years(c_appear_seconds, p_timeline)
    v_hold = seconds_to_years(c_hold_seconds, p_timeline)
    v_fade = seconds_to_years(c_fade_seconds, p_timeline)

    if p_age_years < -v_appear:
        return 0.0

    if p_age_years < 0.0:
        # Fading in just ahead of the event, so the eye is already there
        return 1.0 + p_age_years / v_appear

    if p_age_years <= v_hold:
        return 1.0

    if p_age_years <= v_hold + v_fade:
        return 1.0 - (p_age_years - v_hold) / v_fade

    return 0.0

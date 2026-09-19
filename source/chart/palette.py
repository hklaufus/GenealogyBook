"""The colours the chart is drawn with, and why they are these ones.

Every value here was computed rather than chosen by eye, against the light land
surface the marks actually sit on, and checked with the six data-visualisation
colour checks: OKLCH lightness band, chroma floor, colour-vision-deficiency
separation (Machado-Oliveira-Fernandes 2009, severity 1.0), the normal-vision
floor, and WCAG contrast. Because this is a map rather than a bar chart, the
separation checks are run over *all* pairs, not only adjacent ones - two marks can
land next to each other anywhere.

The channels are deliberately split so they cannot be confused with one another:

  event rings   carry identity, so they are chromatic and mutually separable
  people        carry depth in time, so they are achromatic - a grey ramp never
                competes with a ring colour for the viewer's attention
  descent       is background structure, so it is neutral ink at low opacity
  migration     is the one structural line that is an event in itself, so it gets
                a reserved hue inside the validated set

Validated result for the five chromatic slots, all pairs, on #f6f3ee:
  worst normal-vision Delta E 15.2 (floor 15.0)
  worst min(protan, deutan) Delta E 12.2 (target 8.0)
  every slot inside the lightness band, above the chroma floor, contrast >= 3.3
"""

# Surfaces the marks are drawn on. The validator needs these; they are also what
# basemap.RasterCache paints.
c_surface_land: str = '#f6f3ee'
c_surface_water: str = '#dfe9f3'

# Event categories. Four chromatic slots; anything else is folded into a neutral
# "other" rather than given a generated hue, because six mutually distinguishable
# hues do not exist on this surface - the search bottoms out at five.
c_category_vital: str = '#4483eb'
c_category_family: str = '#b02a2f'
c_category_livelihood: str = '#aa7e00'
c_category_residence: str = '#7e40ac'
c_category_other: str = '#6b7280'

# The one structural line that is also an event
c_migration: str = '#cf5291'

# Descent is the background of the film, not an event in it, so it stays neutral
c_descent: str = '#5b6472'

# People, coloured by how far back they sit. Achromatic by design. Thirteen
# generations cannot be given thirteen individually readable steps - that would need
# a lightness difference of 0.06 per step and there is only 0.32 of usable range
# above the contrast floor - so this is a gradient that shows direction, recent to
# distant, and the legend says so. It is not a scale to read a generation number off.
c_generation_ramp: list[str] = [
    '#79818e', '#717986', '#6a717e', '#626976', '#5b626e', '#535a67', '#4c535f',
    '#454c58', '#3e4450', '#373d49', '#303642', '#29303b', '#232934']

c_ink: str = '#24292f'
c_ink_muted: str = '#57606a'
c_label_ink: str = '#1c2128'
c_label_face: str = '#ffffff'

c_border: str = '#7a6a5a'
c_river: str = '#b9cbdd'
c_coast: str = '#8d99a4'


def get_category_colour(p_category: str) -> str:
    """
    The colour for an event category.

    :param p_category: an extract.c_category_* value
    :return: str
    """

    return c_category_colours.get(p_category, c_category_other)


# Imported lazily by name to avoid a circular import with extract
c_category_colours: dict = {
    'vital': c_category_vital,
    'family': c_category_family,
    'education': c_category_livelihood,
    'profession': c_category_livelihood,
    'residence': c_category_residence,
    'other': c_category_other}

# What the legend shows: the folded set, not the raw categories
c_legend_entries: list[tuple] = [
    ('birth, death', c_category_vital),
    ('marriage', c_category_family),
    ('work, study', c_category_livelihood),
    ('residence', c_category_residence),
    ('other', c_category_other)]

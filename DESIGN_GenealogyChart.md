# GenealogyChart — Design Report

**Status:** milestones 1 and 2 implemented; 3 onwards still design
**Date:** 2026-09-17, updated 2026-09-18
**Scope:** an animated map of the places in the start person's ancestor tree, with
life events ballooned at the right place and the right time, a camera that zooms to
follow the family, and period-correct geopolitical borders.

---

## 1. Summary

GenealogyChart is a second application on top of the Gramps reading layer that
already powers GenealogyBook. It reads the same `db/sqlite.db` and the same
`config/config.xml`, and produces an MP4 instead of a LaTeX book.

The design rests on one structural decision: **do not animate the database,
animate a table.** A single extraction pass flattens Gramps into a tidy DataFrame
of timed, located facts. Everything downstream — trajectories, camera, rendering —
operates on that table with pandas and matplotlib, never touching SQLite. That
keeps the render loop fast, makes the pipeline iterable in seconds, and confines
all Gramps schema knowledge to one module.

Four decisions were settled in discussion before this report (§8 records the
alternatives that were rejected):

| Decision | Chosen |
|---|---|
| Code location | new `source/chart/` subpackage in this repo |
| Population | ancestors + siblings, as the book uses |
| Camera | continuous zoom, EMA-smoothed in log space |
| Rendering | pre-rendered basemap raster pyramid per era, plain matplotlib axes |
| Privacy | honour the Gramps `private` flag (§7.3) |
| Missing coordinates | `--report` auto-fills them via Nominatim, clearly marked for manual verification (§4.10) |

---

## 2. What the data supports

Measured against `db/sqlite.db` on 2026-09-17.

| Metric | Value |
|---|---|
| persons / families / events / places | 923 / 310 / 2032 / 513 |
| events carrying a year | 1793 |
| date range | **1570 – 2026** (456 years) |
| places with lat/long | 183 of 513, as decimal-degree **strings** |
| dated events resolving to coordinates | **967 (54%)** |
| … of which direct | 774 |
| … of which inherited from an enclosing place | 193 |
| dated events with a place but no coordinate in its chain | 314 |
| dated events with no place at all | 512 |
| place hierarchy depth | 0–5 levels (`enclosed_by`) |

Roughly a thousand placeable moments across four and a half centuries — enough for
a compelling film, but the sparseness is real and it is a **data** problem, not a
code problem. Inheriting coordinates from enclosing places only buys 193 extra
events, so that is not the fix; the fix is filling coordinates in Gramps.

Two incidental findings from reading the existing code:

- `place.Place` walks `enclosed_by` with a fresh `SELECT` per level and nothing is
  cached. Tolerable for the book; for the chart, every event needs its place chain
  resolved, so this must be cached or bulk-loaded.
- `__private__` is decoded on every object but is never used to filter anything.
  438 persons have no death event. This matters if the video leaves the family
  (§7.3).

---

## 3. Where the code lives

### Decision: one repo, new `source/chart/` subpackage

```
source/
├── person.py, place.py, event.py, date.py, ...   (untouched)
├── gen_book.py, person_chapter.py, ahnentafel_chapter.py, latex.py
└── chart/
    ├── __main__.py
    ├── cohort.py
    ├── extract.py
    ├── geo.py
    ├── trajectory.py
    ├── timeline.py
    ├── camera.py
    ├── basemap.py
    └── render.py
```

Run as `cd source && python -m chart`.

Because the working directory is already `source/`, the existing bare-import
convention (`import person`) keeps working from inside the subpackage with no
changes at all to the book pipeline. Given that there is no test suite, not
touching a working PDF generator is worth a great deal.

### Deliberately deferred: promoting the shared layer

Later, the 15 data-model modules (`person`, `family`, `event`, `place`, `media`,
`note`, `tag`, the `*_ref` helpers, `date`, `type`, `place_name`, `styled_text`,
`gramps_db`, `language`) should move into a `grampsread/` package, leaving
`genbook/` and `genchart/` as two applications on top, run from the repo root:

```
GenealogyBook/
├── grampsread/     shared Gramps 6.0 reading layer
├── genbook/        LaTeX book generator
├── genchart/       animated map
├── config/  db/  book/  out/
```

That also removes the `cwd == source/` constraint and fixes the
`support_functions.get_country_*` bug where `cow.txt` is read from the working
directory but lives in `config/`.

**Regression net for that refactor: a `.tex` golden-file diff.** The move is meant
to be purely mechanical, and the generator already emits a large precise artefact —
`book/MyBook.tex` plus 913 files in `book/chapters/`, covering dates, translations,
LaTeX escaping, TikZ timelines and media selection. So use it as the fixture:

1. Before touching anything, run `cd source && python main.py` and copy `book/`
   aside.
2. Do the refactor.
3. Run it again and `diff -r` the two chapter trees.
4. Byte-identical output proves the move changed nothing observable. A single
   differing `I9999.tex` points straight at the person and the section.

This proves behaviour is unchanged, not that it was ever correct — it is a
refactoring net, not a correctness test.

Three caveats, from checking the pipeline for nondeterminism:

- `person_chapter.py:1241` and `:1252` call `datetime.date.today()` to bound the
  timeline of persons with no death date, so **output depends on the current date**.
  Take both snapshots on the same day, or those persons will show spurious diffs.
- `gramps_db.get_tag_dictionary()` builds a dict from a query with no `ORDER BY` —
  stable in practice for an unchanged database file, but not guaranteed.
- Diff the `.tex` files only; figure PNGs may carry varying metadata.

**Running it without clobbering `book/`:** `<Exclude>` is currently empty, so
nothing is protected from regeneration and a bare `python main.py` will overwrite
any hand-edited chapter. `Book.__init__` accepts `p_config_file` (default
`../config/config.xml`), so a config copy with `<BookPath>` and `<ChapterPath>`
pointing at a scratch directory gives a clean-room run — but `main.py` calls
`gen_book.Book()` with no argument, so this needs a two-line driver or a CLI flag.

A separate repository was rejected: it would duplicate or submodule precisely the
layer that breaks when Gramps changes its schema, as the 5.x→6.0 move from pickled
tuples to JSON did.

---

## 4. Pipeline

### 4.1 `cohort.py` — who is in the film

Generalises `ahnentafel_chapter.__create_generation_list__`: direct ancestors of the
start person plus their siblings, carrying the generation index and preserving the
pedigree-collapse deduplication (keep the occurrence closest to the subject).
Optionally extends forward to descendants so the film can run to the present.

Config: `<ChartScope>`, `<MaxGenerations>`.

### 4.2 `extract.py` — Gramps → tidy table

The only module that touches the data-model layer. For each person in the cohort,
collect their own events plus family events where they hold a partner role, reusing
`Person.get_events()` and the `gramps_db.c_*_events_set` groupings that already
decide which section an event belongs to in the book.

One row per fact:

```
person_handle, gramps_id, name, generation, branch,
event_type, role, date_start, date_end, date_precision,
place_handle, place_name, lat, lon, coord_level
```

Reads are wrapped in a handle-keyed cache; the `place` table is bulk-loaded into a
dict up front (all 513 rows read in milliseconds, versus thousands of recursive
queries). The resulting frame is cached to disk so downstream iteration never
re-reads the database.

### 4.3 `geo.py` — coordinates and their precision

- Parse Gramps lat/long **strings**: decimal degrees today, but handle DMS
  (`52°5′N`) since Gramps permits it.
- Inherit a coordinate from the nearest enclosing place that has one, and **record
  which level supplied it** (`coord_level`: street / city / region / country).
- Precision drives the mark: a country-level coordinate must not be drawn as a
  pinpoint, but as a soft blob sized to its uncertainty. Drawing an inherited
  country centroid as a sharp dot would be a lie about the data.
- **A country resolves to its centroid, not to its capital** (decided 2026-09-19).
  Using the capital was considered: it avoids the cases where a centroid lands in
  empty terrain. It was rejected because
  a record naming only a country does not support placing anyone in its capital; a centroid says "somewhere in this
  country", which is what the record actually supports. The other centroids are
  already sensible.
  It affects 4 of 940 placed facts either way. The real fix for those events is a
  more precise place in Gramps.
- `config/geocache.csv` — hand-editable overrides, so coordinates can be fixed
  without editing Gramps, and with no network dependency at render time. This is
  also the file `--report` auto-fills (§4.10).
- Deterministic hash-based jitter so co-located events do not stack into one dot.

### 4.10 Coordinate autofill — part of `--report`

`--report` does not merely list the gaps; it **fills them and marks them**, writing
`config/geocache.csv` as a review worksheet that the user checks and transfers back into
Gramps by hand. Gramps itself is never written to — the chart only ever reads it.

**Source:** OpenStreetMap Nominatim, queried at no more than 1 request/second per
its usage policy, with a descriptive `User-Agent`. Only place-name strings leave the
machine (`"Voorbeelddorp, Voorbeeldprovincie, Nederland"`) — never person names, dates or
IDs. Responses are cached on disk, so re-running `--report` re-queries nothing.

**Query strategy** — build the query from the place's `enclosed_by` chain, then fall
back by dropping levels, recording which level succeeded:

| Attempt | Query for `P9999` |
|---|---|
| 1. full chain | `Voorbeeldfeld, Voorbeeldland, Preußen, Deutschland` |
| 2. own name + country | `Voorbeeldfeld, Deutschland` |
| 3. bare name | `Voorbeeldfeld` |

A match at level 2 or 3 means a historical or vanished parent (Preußen, Danzig) and
is flagged for review, not silently accepted.

**Automatic plausibility checks** — each produces a note, and any note sets the row
to `CHECK` rather than `OK`:

1. **Country mismatch** — the country Nominatim returns is compared with the country
   in the Gramps chain, through an endonym alias table (`Nederland`/`Netherlands`,
   `Deutschland`/`Germany`, `Oostenrijk`/`Austria`/`Österreich`, …).
2. **Distance sanity** — distance to the nearest place that already has a verified
   coordinate; beyond ~200 km, flag it.
3. **Reduced query** — matched only after dropping hierarchy levels (above).
4. **Coarse type** — `Country`, `State`, `Province`, `Region`, `County`,
   `Department`, `District` get a centroid, not a location. Flagged so they render
   as blobs (§4.3) and are never mistaken for pinpoints.
5. **Competing candidates** — more than one result returned; the first was taken.
6. **Low OSM importance** — below ~0.25, the match is weak.

**Worksheet columns** — provenance is explicit, so nothing auto-filled can be
mistaken for something the user entered:

```
gramps_id; place_name; place_type; full_label;
dated_events; all_events;          <- why this row is worth your time
latitude; longitude;
status;                            <- OK | CHECK | FAILED
confidence; matched_name; matched_kind; query_used;
km_to_nearest_known; notes;        <- the evidence behind the status
source;                            <- always "nominatim-auto"
checked                            <- empty; the user fills this in
```

The file carries a header comment naming the source, the ODbL licence, and the fact
that the coordinates are unverified. Rows are ordered by dated-event count, so the
highest-value checks come first.

**Idempotency (important).** `--report` **merges**, never overwrites. Any row whose
`checked` column is non-empty, or whose lat/lon differs from what the geocoder
returned, is treated as human-authored and left exactly alone. Only blank and
previously-unflagged rows are refreshed. Without this, one re-run would destroy an
afternoon of manual verification.

**How the chart uses unverified coordinates.** By default it uses them, so the map
is useful immediately, but marks them as unverified precision and states the count
in the report. `--strict-coords` restricts the chart to coordinates from Gramps plus
rows with `checked` filled in, for when the film is final.

### 4.4 `trajectory.py` — where each person is, over time

A life becomes a piecewise-constant location: the person sits at their birth place
until their next located event, then moves. Gaps are filled forward from the last
known place and backward from birth.

Each change of location becomes a **migration arc**, drawn as a curve that grows
over a second or two. This is what turns blinking dots into a story of movement.

### 4.5 `timeline.py` — the global clock

- Range: earliest to latest dated event in the cohort (1570–2026 today).
- Year-only dates snap to mid-year. Ranges and spans (`modifier` 4 and 5, already
  handled in `date.Date`) distribute across their span rather than snapping.
- At 4 frames per year, 456 years is ~1830 frames ≈ 73 s at 25 fps.
  `frames_per_year` is the knob trading film length against smoothness.

### 4.6 `camera.py` — the zoom

This is the subtle part, and where naive implementations look bad.

Per timestep:

1. Collect active locations, weighted by temporal proximity to the current moment.
2. Take a **percentile-clipped** bounding box (5th–95th), so a single distant
   emigrant does not yank the view out to a world map.
3. Pad it; enforce a minimum extent (~50 km) and the figure's aspect ratio.

Then, critically: compute the centre and zoom series **for the entire timeline up
front** and smooth them — EMA or Savitzky-Golay, with zoom smoothed in **log space**
so zooming in and out are symmetric. Per-frame bounding boxes without smoothing
produce visible jitter on every frame.

*Measured after milestone 5, and fixed:* smoothing alone left **7% of frames showing
not one living person** — the view settles between two clusters and shows empty
country. Three attempts, each wrong in an instructive way:

1. **Widen until the fit is contained.** Removed every empty frame, but pushed the
   median width from 6° to 13° and the peak to 233° — most of the planet. Zooming out
   to hold an outlier is precisely what the percentile clip exists to prevent.
2. **Leash the centre to the raw fit.** Kept the zoom (peak 20°) but only reached 3.2%,
   and it turned out I was leashing and *then* re-smoothing, which handed the
   constraint straight back.
3. **Diagnose instead of guess.** The empty frames were three short episodes — 1586–95,
   1949, 1998–2000 — where only 2–10 people are alive, the view is ~3° wide, and the
   nearest of them sits 1.4–1.9° away. The binding constraint was the smoothed
   **width**, not the centre.

The fix is a width floor at the raw fit, capped at 3× what the smoothing chose so a
transatlantic moment cannot snap the film open, plus the centre leash. Result:
**1.1% empty frames, peak width 47°**, median 9.1°.

*As built:* the EMA is run **forwards and then backwards**, which cancels the lag a
single pass introduces — a one-way filter leaves the camera permanently trailing the
family it is following. Computing the whole path up front is what makes this possible
at all: a zero-phase filter needs to see the future as well as the past. Events are
weighted 4× against mere presence, decaying over three years, so the camera favours
what is happening over where people merely are. Frames with nobody on the map hold the
previous framing rather than cutting away.

Outliers outside the frame get an arrow at the frame edge rather than forcing a
zoom-out.

### 4.6b `cities.py` — landmark cities

Added 2026-09-19 on request. A fixed set of 64 towns that were already established and
locally significant well before the film begins in 1570 and still exist, so drawing
them is true across the whole span rather than only at its recent end. 62 resolve; the
coordinates come from Natural Earth, and from Wikidata for the ones Natural Earth's
sparse 7,342-place global selection omits — which is most of the
smaller Dutch towns. None are typed in by
hand.

They are drawn as uniform markers with a name and **no size**, because the data to
size them honestly does not exist in reach. The Reba/Reitsma/Seto historical urban
populations (city, lat, lon, **year**, population, 3700 BC–AD 2000) would do it, but
sits behind a SEDAC registration; the open substitutes are archaeological ruins with
no populations, an AD-2000-only snapshot, and Wikidata's **13 population records
before 1850 across four cities**. Sizing them by present-day population instead would
put twentieth-century conurbations on a seventeenth-century map — the same class of
anachronism that got the borders turned off.

### 4.7 `basemap.py` — geography and era borders

Built in milestone 2. Three parts:

**`EraLibrary`** — downloads each era's GeoJSON once into `cache/basemaps/`, repairs
invalid rings with `buffer(0)`, simplifies at 0.02° and caches the result as WKB. The
tolerance is part of the cache filename, so changing it cannot silently reuse geometry
simplified for a different one. An `ATTRIBUTION.txt` naming the source and its GPL-3.0
licence is written into the cache directory on first use.

**Border rendering** — each border is drawn twice: a wide, very faint halo beneath a
thin line. That reads as a soft edge without any image filtering, which is the honest
way to draw boundaries this uncertain. Line weight and dash pattern come from the
dataset's own `BORDERPRECISION` field (1 approximate, 2 moderate, 3 settled in law),
so the map shows how sure it is.

**`RasterCache`** — renders an era-and-tile to a PNG with no axes or margins, so the
image maps exactly onto its geographic extent. A camera view is snapped to a pyramid
of extent widths (each half the one above) and aligned to a grid of that size, with a
1.6× margin so the camera can pan inside one tile. Measured: 4.75 s for a first
render, 0.000 s thereafter, and a 0.4° pan reuses the same tile. Over ~1830 frames
that is the difference between a handful of renders and about two and a half hours.

**Terrain (added 2026-09-19).** The background is Natural Earth's cartographic terrain
sheet — land tinted by cover and elevation, water by depth, with shaded relief —
downloaded once and cached, then cropped per tile. Neither the 50m sheet (30 px per
degree) nor the 10m one (60) is sharp at a 9° view, which wants about 160, so the
terrain is a soft wash of colour and every edge the eye actually reads is drawn as
vector on top of it.

It also invalidated the palette. Re-validated against the terrain, **every mark fell
below the 3:1 contrast minimum over open sea**, and washing the terrain pale enough to
fix it (alpha 0.35) still only reached 2.85 while discarding the colour it was added
for. The marks therefore carry a white halo and the lines a pale casing — the
secondary encoding a contrast warning obliges — so a mark is read against its own halo
rather than against whatever is behind it.

**Zoom fade (added during milestone 2, not in the original design).** These outlines
were drawn for global and continental maps. Zoomed to a province they visibly disagree
with the Natural Earth coastline — a border running through the IJsselmeer, for
instance — and a national boundary means little at village scale anyway. Borders
therefore fade linearly from full strength at 6° of width to nothing at 1°, rather
than asserting a precision the data does not have.

### 4.8 `render.py` — frames to MP4

**Do not use cartopy per frame.** Cartopy reprojects and redraws its features
whenever the axes extent changes; with a continuously moving camera that is the
entire frame cost, on every frame, and matplotlib blitting cannot help because the
extent is what changes.

Instead:

1. Per border era, pre-render the basemap **once** with cartopy into a projected
   raster — a small pyramid of 3–4 zoom levels (world / continent / region / local)
   at roughly 4000 px, cached to disk.
2. Project every event coordinate once, with `pyproj`.
3. Animate on **ordinary matplotlib axes in projected metres**: `imshow` the raster,
   move the camera with `set_xlim`/`set_ylim`, and swap-and-crossfade raster levels
   when the camera crosses a scale threshold.

Panning and zooming then cost almost nothing and are perfectly smooth. Output via
`FuncAnimation` and the `ffmpeg` writer.

**Balloons.** Annotation boxes with leader lines, appearing slightly before their
date and fading out after. Concurrent balloons are capped at 6, otherwise a plague
year becomes a wall of text.

*As built:* four things the first version got wrong, all found by looking at rendered
frames rather than at the code.

1. **Slots are assigned before rendering, not per frame.** Choosing per frame makes
   labels blink: an event that loses a contest one frame and wins the next flickers.
   Each balloon now holds a slot for its whole lifetime.
2. **Candidates are scored as rectangles, not points.** Two labels can be offset in
   different directions and still overlap completely, because a name is far wider than
   the gap between two candidate positions.
3. **Two rings of candidates, not one.** Only about four long labels fit around a
   single anchor, and a whole family baptised in one village needs more room.
4. **Points and pixels must not be mixed.** Anchors and the frame come from matplotlib
   in display *pixels*; font sizes and offsets are in *points*. Comparing them directly
   understates every box by dpi/72 — a factor of 1.39 here — which is why labels kept
   being placed half outside the frame however heavily that was penalised.

Rather than queue the events that cannot get a slot, their **label** is dropped and
their ring still rings at the right place and time. Queueing would show a label at a
date the event did not happen. A label that would still be cut off by the frame edge is
omitted for those frames and returns when the camera makes room.

**Kinship edges.** A fading line showing descent. Without this the result is a dot
map; with it, it is a genealogy.

*As built, and changed on evidence:* the design said to draw from the parents'
**marriage** place to the child's birth place. Measured on this database that gives
132 candidate edges of which only **37** survive, because 95 children were born within
a kilometre of where their parents married — most couples settle and stay, so the edge
has no length to draw. Anchoring instead on the **parents' birth places** gives 288
candidates and **172** usable edges, and says something more interesting: not where a
family formed, but how far each generation started from the last.

**Overlays.** Year readout, border-era label, generation legend, optionally a side
panel listing currently living persons.

**Colour, as built in milestone 5 — computed, not chosen.** The palette lives in
`palette.py` and was validated against the light land surface the marks actually sit
on, using all-pairs comparison (a map, not a bar chart: two marks can land next to
each other anywhere). The original hand-picked palette **failed**: `residence` and
`other` sat below the chroma floor and read as grey, `other` missed contrast, and
`education`/`residence` failed the hard normal-vision gate at ΔE 11.7.

The channels are now split so they cannot be confused:

| Channel | Encoding | Why |
|---|---|---|
| event rings | 4 chromatic hues + a neutral "other" | identity |
| people | achromatic grey ramp | depth in time, never competes with a ring |
| descent | neutral ink, low opacity | background structure |
| migration | one reserved hue inside the validated set | a structural line that is also an event |

Validated result for the five chromatic slots, all pairs, on `#f6f3ee`: worst
normal-vision ΔE **15.2** (floor 15.0), worst min(protan, deutan) ΔE **12.2** (target
8.0), every slot inside the lightness band and above the chroma floor, contrast ≥ 3.3.

Two consequences worth recording. **Six mutually distinguishable hues do not exist on
this surface** — the search bottoms out at five — so `education` and `profession` fold
into one "work, study" slot and anything else folds into a neutral "other" rather than
getting a generated hue. And **thirteen generations cannot have thirteen readable
steps**: that needs ΔL ≥ 0.06 per step and there is only 0.32 of usable range above the
contrast floor, so the generation ramp is a gradient showing direction, not a scale to
read a number off, and the legend says as much.

### 4.9 `__main__.py` — CLI

```
--config PATH          default ../config/config.xml
--start-person ID      default <StartPersonId>
--from-year / --to-year
--fps / --frames-per-year
--out PATH             chart.mp4
--preview YEAR[,YEAR]  render still frames only, no animation
--report               coverage table + autofill config/geocache.csv (§4.10)
--report --no-geocode  coverage table only, no network access
--strict-coords        ignore unverified auto-filled coordinates
```

`--preview` and `--report` matter more than they look: they make the whole pipeline
iterable in seconds instead of minutes.

---

## 5. Historical borders — off by default

**Decided after watching the film (2026-09-19): borders are opt-in, `--borders`.**
These outlines are digitised for global and continental maps. At the scale this film
usually sits at — a median view about 9° wide — they diverge visibly from the real
coastline and cut across water, which reads as an error rather than as history. The
zoom fade added in milestone 2 softened that; it did not fix it. Turning them off by
default is the honest answer, and the terrain, coastline and rivers carry the map
perfectly well without them.

With borders off there is no era on screen, so the era caption disappears and the
historical-basemaps attribution drops out of the credits — crediting a dataset the
frame does not draw would be a false statement about where the picture came from.

If they are ever wanted on by default, the fix is to clip the era polygons against
the Natural Earth land mask so they cannot run through sea. That is real work and was
not done.

The rest of this section describes them as they are when enabled.

### Available data

| Source | Coverage | Licence | Verdict |
|---|---|---|---|
| [aourednik/historical-basemaps](https://github.com/aourednik/historical-basemaps) | world, 21 snapshots 1500–2010 | GPL-3.0 | **chosen** |
| [CShapes 2.0](https://journals.sagepub.com/doi/full/10.1177/00220027211013563) | 1886–2019, rigorous | free, academic | too late to help |
| [Euratlas](https://www.euratlas.net/history/europe/gis.html) | one detailed map per century, 1–2000 AD | **commercial** | best quality, paid |
| Natural Earth | modern borders; all-era physical geography | public domain | already used via `cfeature` |

Snapshots available in our range: **1500, 1530, 1600, 1650, 1700, 1715, 1783, 1800,
1815, 1878, 1880, 1900, 1914, 1920, 1930, 1938, 1945, 1960, 1994, 2000, 2010.**
The largest gap is 1715→1783 (68 years). Before 1500 and after 2010 the ends are
clamped.

### Handling

- `basemap.boundaries_for(year)` returns the nearest **preceding** snapshot and holds
  it constant until the next one. **No polygon morphing** — interpolating between
  1715 and 1783 would invent history.
- Show the era on screen ("borders as of 1715") so the film does not overclaim.
- Crossfade only the boundary layer at era changes, over ~0.5 s.
- Draw borders as translucent, slightly blurred lines rather than crisp ones. The
  dataset's own README recommends this, warns that it is work in progress, and notes
  that national boundaries only become meaningful in Europe after the Peace of
  Westphalia (1648) — directly relevant, since a Central European lineage sits in the
  Holy Roman Empire, the messiest region on the map.
- Physical layers (land, ocean, rivers, lakes) come from Natural Earth and never
  change; at this scale that is accurate for all eras.
- Parse, simplify (`shapely.simplify`) and reproject each era once, cached.
- Attribute the dataset in the credits. It is GPL-3.0; for a family video this is
  immaterial, but it matters if the film is published.

---

## 6. Environment

Verified present on this machine:

| | |
|---|---|
| cartopy | 0.25.0 |
| matplotlib | 3.10.8 |
| shapely | 2.1.2 |
| pyproj | 3.7.2 |
| pandas / numpy | 2.3.3 / 2.4.6 |
| Pillow | 12.3.0 |
| ffmpeg | `/usr/bin/ffmpeg` |
| matplotlib writers | pillow, ffmpeg, ffmpeg_file, html |

`geopandas` and `fiona` are **missing but not needed**: GeoJSON reads fine with
`json` + `shapely.geometry.shape`, and cartopy's `add_geometries` draws it.

---

## 7. Risks and open questions

### 7.1 Coordinate coverage — addressed by autofill

The headline 54% overstates the problem. Measured on 2026-09-17:

- **169** places have no coordinate anywhere in their `enclosed_by` chain.
- Of those, only **83 are referenced by any event** — and those 83 account for
  **all 314** of the missing dated events. The other 86 are unreferenced and can
  wait.
- The top five alone account for 158 of the 314 events.

- By type: 31 Village, 13 Town, 12 Unknown, 6 City, 6 Street, 4 Municipality,
  4 Country, 2 Cemetery, and one each of Building, Province, State, District,
  Hamlet.

So this is 83 ordinary, well-identified north-west European settlements carrying
full administrative context — close to the easiest possible geocoding problem.
`--report` fills them automatically and marks them for checking (§4.10), which
turns a long manual chore into a verification pass ordered by value.

Residual risk is not coverage but **silent wrong answers**: the Unknown-type places
and the historical names (`Danzig`, `Voorbeeldfeld, Voorbeeldland, Preußen`, placeholder names)
are where a geocoder guesses confidently and wrongly. That is what the plausibility
checks and the `checked` column exist for, and why the chart can be forced to
`--strict-coords` before the film is considered final.

### 7.2 Camera tuning

Continuous zoom is the right look but needs iteration on smoothing window,
percentile clip and minimum extent. `--preview` exists for exactly this. If tuning
proves frustrating, the staged-zoom fallback (world → continent → country →
province with eased transitions) remains available and is more legible, if less
cinematic.

### 7.3 Privacy — decided: honour the Gramps `private` flag

**Decision (2026-09-17): the chart excludes anything flagged private in Gramps.**
Chosen because the flag is already the natural place to express this and is easy to
set per person in the Gramps UI — no second mechanism to keep in sync, and the
decision lives with the data rather than in config.

Implementation notes:

- `cohort.py` drops persons with `__private__` set. A private person is removed
  **without breaking the pedigree walk**: their ancestors are still traversed, so
  excluding a living parent does not silently delete that whole branch of the tree.
- `extract.py` drops events and places with `__private__` set, independently of the
  person, so a single sensitive event can be hidden without hiding the person.
- This is a mechanism for the user to apply, not a filter that hides anything by
  itself.
- A private person still contributes their *structural* position (they remain a link
  between generations) but emits no dot, no balloon and no name.
- The `--report` output states how many persons, events and places were suppressed,
  so a mis-set flag is visible rather than silent.

Deliberately **not** doing: a `<PrivacyCutoff>` year, or suppressing the 438 persons
who have no death event. Both were considered and rejected as blunter than the flag.

### 7.4 Border accuracy

Coarse and contested for early modern Central Europe. Mitigated by honest rendering
(§5) rather than solved.

### 7.5 Render time — measured, then fixed

Measured at milestone 3: 885 s for 1828 frames. Milestone 4's labels pushed it higher.

The cause was that matplotlib resamples whatever array it is given down to the axes
size on **every** draw, so passing the whole 2600 px tile cost the same whether the
camera showed a continent or a village — and that dominated the frame. Milestone 5
slices the tile to the visible window first, with a margin, quantised to 64 px so a
slow pan reuses one slice for many frames. Measured on the same 80-frame range: **24 s
before, 13 s after.**

---

## 8. Rejected alternatives

| Rejected | Why |
|---|---|
| Separate repository | duplicates or submodules the layer that breaks on Gramps schema changes |
| Full repo restructure first | touches every import and risks a working PDF pipeline before the chart has proven itself; deferred, not abandoned, with a `.tex` diff as its net |
| `source/chart_*.py` flat modules | the flat namespace is already 24 modules |
| Direct ancestors only | fewer dots, but loses the texture siblings give |
| All 923 persons | becomes a cloud rather than a lineage |
| Staged / fixed-extent camera | kept as fallback; continuous zoom preferred |
| Cartopy per frame | reprojects features on every extent change; defeats blitting |
| Interpolating borders between eras | would invent history |
| Geocoding at render time | network dependency in the render loop; geocoding happens once in `--report`, cached to `geocache.csv` (§4.10) |
| Writing coordinates back into Gramps | the chart stays strictly read-only on the database; the worksheet keeps the user as the one who commits a coordinate |
| Offline GeoNames dump | considered as the geocoding source; weaker on the 6 streets, 2 cemeteries and 1 building, and needs per-country downloads. Nominatim chosen instead |
| Accepting auto-filled coordinates silently | provenance columns and `--strict-coords` make unverified data visible and excludable |
| Pre-generating a full tile pyramid per era | which extents the film visits is decided by the camera, so tiles are rendered on demand and snapped to a pyramid instead; nothing is rendered that the camera never reaches |
| Drawing period borders at every zoom | at village scale they disagree with the coastline and mean little; they fade out below 6° instead (§4.7) |
| Animating in projected metres via pyproj | the cached tiles are already equirectangular, so the film animates in plain longitude/latitude with the cos(latitude) correction folded into the camera's extents. Same result, one fewer moving part, and no per-frame reprojection either way |
| Setting an axes aspect ratio in the renderer | `imshow` resets the axes aspect to `'equal'`, which letterboxes the map into a band. The correction belongs in the camera extents, and the image artists pass `aspect='auto'` |
| Kinship edges from the parents' marriage place | measured: 37 usable edges, because most children are born where their parents settled. Parents' *birth* places give 172 and show generational movement instead (§4.8) |
| Queueing events that cannot get a balloon slot | that would put a label at a date the event did not happen; the label is dropped and the event's ring still fires correctly |
| Labelling every event | births, marriages and deaths only — labelling every residence and occupation as well buries the life events the film is about |

---

## 9. Milestones

1. **Coverage, autofill and stills** *(done)* — `cohort.py`, `extract.py`, `geo.py`,
   `--report` (including the Nominatim autofill of §4.10) and `--preview`. Produces
   the marked `geocache.csv` worksheet and still frames at chosen years. This also
   hands the user the verification pass they can work through in parallel with
   milestones 2–3. If the stills look right, the rest is camera smoothing and
   patience.
2. **Basemap eras** — `basemap.py`, raster cache, era switching, borders on the
   stills. **Done.** 17 eras cached (35 MB) covering 1570–2026; stills carry period
   borders and an era label; polities are named on the map.
3. **Motion** — `timeline.py`, `trajectory.py`, `camera.py`, `render.py`; first full
   MP4, no balloons. **Done.** 1824 frames at 25 fps; ~0.25 s per frame.
4. **Annotation** — balloons, collision avoidance, kinship edges, overlays. **Done.**
   Labels restricted to life events (births, marriages, deaths); a generation legend
   and a source-credit line added.
5. **Polish** — colour and mark encoding, titles, credits, output settings. **Done.**
   Validated palette in `palette.py`, shared by the film and the stills; opening title
   card; category legend; `--resolution` and `--bitrate`; and the tile-crop performance
   fix below.
6. **Later, separately** — promote `grampsread/`, verified by `.tex` diff.

Milestone 1 is deliberately small and de-risks the rest.

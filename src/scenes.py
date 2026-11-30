"""Weather art: the animated 10x11 forecast icon and the animated backdrop
scenes the dashboard composes underneath its overlays. Same contract as the
rest of the rendering: pure, deterministic in the `frame` tick, draws into
any PicoGraphics-like `d`. No board imports here.
"""

from render import (BOLT, CLOUD, CLOUD_MID, CLOUD_SHADE, FOG, HI, LO, MOON,
                    RAIN, SNOW, STORM_CLOUD, STORM_HI, STORM_SHADE, SUN,
                    SUN_DIM, TEXT_Y, WIDGET_X0, WHITE, co2_color,
                    draw_small_text, small_text_width)


def kind_of(code):
    if code in (0, 1):
        return "clear"
    if code == 2:
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code >= 95:
        return "storm"
    if code in (85, 86):
        return "snow"
    if code >= 80:
        return "showers"
    if code == 75:
        return "heavysnow"
    if code >= 71:
        return "snow"
    if code == 65:
        return "heavyrain"
    if code in (51, 53, 55):
        return "drizzle"
    return "rain"


# --- animated weather icon, 10x11 in the left part of the matrix -----------
# Hand-drawn 10x11 pixel icons (tuned visually in the sim), animated per kind:
# twinkling sun rays and stars, shaded cloud underside, drifting fog bands,
# falling rain/snow streaks, flashing bolt.

# Cloud occupies rows 1..6, leaving rows 7..10 for precipitation: FALL_ROWS
# rows of falling drops, staggered per column so they never move in lockstep.
# y = CLOUD_BOTTOM + (frame//speed + phase) % FALL_ROWS increases every tick
# and wraps at the bottom -> drops always fall down and respawn at the top.
CLOUD_BOTTOM = 7
FALL_ROWS = 4  # rows 7..10

# 10-wide cloud as (y, x_from, x_to, color): a darker back puff (CLOUD,
# shifted left, rows 1-3 plus one pixel below at (4,1) to round its bottom —
# a solid contiguous blob, so nothing protrudes) with the pure-white body on
# the right whose left side rises to row 2, plus a white pixel at 1-indexed
# (4,4) that rounds the top-left of the front puff, so the back cloud's left
# side stays visible; interior CLOUD_MID flecks; flat bottom, corners cut.
CLOUD_ROWS = (
    (1, 1, 3, CLOUD),
    (2, 0, 4, CLOUD),
    (3, 0, 2, CLOUD),
    (4, 1, 1, CLOUD),       # rounds the back puff's bottom
    (1, 6, 7, WHITE),
    (2, 4, 8, WHITE),
    (3, 3, 9, WHITE),       # includes the rounding pixel at 1-indexed (4,4)
    (4, 2, 9, WHITE),
    (5, 2, 9, WHITE),
    (6, 3, 8, WHITE),
    (4, 5, 5, CLOUD_MID),   # texture flecks
    (5, 6, 6, CLOUD_MID),
)

# Same two-fluff cloud pushed right/down for partly cloudy (and night
# precipitation), so the sun/moon is tucked *behind* it — drawn first, the
# cloud covers its lower right, which reads as "peeking out".
PARTLY_CLOUD_ROWS = (
    (2, 6, 7, WHITE),
    (3, 4, 9, WHITE),
    (4, 3, 9, WHITE),
    (5, 3, 9, WHITE),
    (6, 4, 8, WHITE),
    (4, 6, 6, CLOUD_MID),
    (5, 5, 5, CLOUD_MID),
)

# 5-wide sun disc (corners cut), symmetric about x=5, rows 3..7; single rays.
SUN_CORE_ROWS = ((3, 4, 6), (4, 3, 7), (5, 3, 7), (6, 3, 7), (7, 4, 6))
SUN_RAYS = ((5, 1), (5, 9), (1, 5), (9, 5), (2, 2), (8, 2), (2, 8), (8, 8))

# Small 3x3 sun peeking out top-left for partly cloudy day.
SMALL_SUN_CORE_ROWS = ((1, 1, 3), (2, 1, 3), (3, 1, 3))
SMALL_SUN_RAYS = ((2, 0), (0, 2), (4, 2))

# Round full moon (clear night) — a clean disc (no bite/knob, not C-shaped)
# plus its stars, which twinkle dim/bright (slow), not on/off.
MOON_PX = ((4, 2), (5, 2), (6, 2),
           (3, 3), (4, 3), (5, 3), (6, 3), (7, 3),
           (3, 4), (4, 4), (5, 4), (6, 4), (7, 4),
           (3, 5), (4, 5), (5, 5), (6, 5), (7, 5),
           (4, 6), (5, 6), (6, 6))
MOON_STARS = ((8, 1), (1, 9))
STAR_DIM = (110, 110, 100)

# Small quarter moon for partly cloudy night / night precipitation, top-left:
# the full disc stays visible (dark half in MOON_DARK, high contrast) with
# the left half plus the other top pixel lit — reads as a quarter moon,
# not a "C".
SMALL_MOON_PX = ((2, 0), (3, 0),
                 (1, 1), (2, 1), (3, 1), (4, 1),
                 (1, 2), (2, 2), (3, 2), (4, 2),
                 (1, 3), (2, 3), (3, 3), (4, 3),
                 (2, 4), (3, 4))
SMALL_MOON_LIT = tuple((x, y) for (x, y) in SMALL_MOON_PX if x <= 2) + ((3, 0),)
MOON_DARK = (55, 55, 52)

# Lightning bolt, rows 7..10, 2-px zigzag (flashes on alternate frames).
BOLT_PX = ((6, 7), (5, 8), (6, 8), (4, 9), (5, 9), (4, 10), (5, 10))


def _rows(d, ox, oy, rows, dx=0, dy=0):
    for (y, xa, xb, col) in rows:
        d.set_pen(d.create_pen(*col))
        d.rectangle(ox + xa + dx, oy + y + dy, xb - xa + 1, 1)


def _cloud(d, ox, oy, dark=False, dy=0):
    # storm cloud: same shape, dark body, darker left bump, light flecks
    tone = {WHITE: STORM_CLOUD, CLOUD: STORM_SHADE, CLOUD_MID: STORM_HI,
            CLOUD_SHADE: STORM_SHADE}
    rows = []
    for (y, xa, xb, col) in CLOUD_ROWS:
        if dark:
            col = tone[col]
        rows.append((y, xa, xb, col))
    _rows(d, ox, oy, rows, dy=dy)


def _sun(d, ox, oy, frame):
    _rows(d, ox, oy, [(y, xa, xb, SUN) for (y, xa, xb) in SUN_CORE_ROWS])
    for i, (x, y) in enumerate(SUN_RAYS):
        # twinkle: alternate rays dim/bright
        d.set_pen(d.create_pen(*(SUN if (i + frame) % 2 == 0 else SUN_DIM)))
        d.pixel(ox + x, oy + y)


def _small_sun(d, ox, oy, frame):
    _rows(d, ox, oy, [(y, xa, xb, SUN) for (y, xa, xb) in SMALL_SUN_CORE_ROWS])
    for i, (x, y) in enumerate(SMALL_SUN_RAYS):
        d.set_pen(d.create_pen(*(SUN if (i + frame) % 2 == 0 else SUN_DIM)))
        d.pixel(ox + x, oy + y)


def _moon(d, ox, oy, frame):
    d.set_pen(d.create_pen(*MOON))
    for (x, y) in MOON_PX:
        d.pixel(ox + x, oy + y)
    for i, (x, y) in enumerate(MOON_STARS):
        # stars twinkle dim/bright at half rate — no hard on/off blink
        d.set_pen(d.create_pen(*(SNOW if (i + frame // 2) % 2 == 0 else STAR_DIM)))
        d.pixel(ox + x, oy + y)


def _small_moon(d, ox, oy):
    for (x, y) in SMALL_MOON_PX:
        col = MOON if (x, y) in SMALL_MOON_LIT else MOON_DARK
        d.set_pen(d.create_pen(*col))
        d.pixel(ox + x, oy + y)


def _fog(d, ox, oy, frame):
    # fog = drifting bands only (no cloud, so it cannot be mistaken for rain);
    # each band is two 4-px segments at staggered heights -> a wavy staircase
    d.set_pen(d.create_pen(*FOG))
    for r, y in enumerate((2, 4, 6, 8)):
        xa = (frame // 2 + r) % 3
        d.rectangle(ox + xa, oy + y, 4, 1)
        d.rectangle(ox + xa + 4, oy + y + 1, 4, 1)


def _fall(d, ox, oy, frame, cols, color, speed=1, streak=1):
    d.set_pen(d.create_pen(*color))
    for i, x in enumerate(cols):
        top = (frame // speed + i) % FALL_ROWS
        for s in range(streak):
            if top + s < FALL_ROWS:  # streak exits at the bottom, then respawns
                d.pixel(ox + x, oy + CLOUD_BOTTOM + top + s)


def draw_icon(d, code, frame, ox=0, oy=0, is_day=1):
    kind = kind_of(code)
    if kind == "clear":
        if is_day:
            _sun(d, ox, oy, frame)
        else:
            _moon(d, ox, oy, frame)
        return
    if kind == "partly":
        # no precipitation rows needed: shift the whole group down so the
        # icon is vertically centered in the 11-row area
        if is_day:
            _small_sun(d, ox, oy + 2, frame)
        else:
            _small_moon(d, ox, oy + 2)
        _rows(d, ox, oy, PARTLY_CLOUD_ROWS, dy=2)
        return
    if kind == "cloud":
        _cloud(d, ox, oy, dy=2)  # no rain: center vertically
        return
    if kind == "fog":
        _fog(d, ox, oy, frame)
        return
    # precipitating kinds: cloud (dark for storm) + animated drops; at night a
    # small moon is tucked behind the cloud and the drops fall under the cloud
    if kind == "storm":
        _cloud(d, ox, oy, dark=True)
        if frame % 2 == 0:
            d.set_pen(d.create_pen(*BOLT))
            for (x, y) in BOLT_PX:
                d.pixel(ox + x, oy + y)
        _fall(d, ox, oy, frame, (2, 8), RAIN, speed=2)
        return
    night = not is_day
    if night:
        _small_moon(d, ox, oy)
        _rows(d, ox, oy, PARTLY_CLOUD_ROWS)
    else:
        _cloud(d, ox, oy)
    if kind == "drizzle":
        _fall(d, ox, oy, frame, (5, 8) if night else (3, 6), RAIN, speed=2)
    elif kind == "heavyrain":
        _fall(d, ox, oy, frame, (2, 4, 6, 8) if night else (1, 3, 5, 7, 9),
              RAIN, streak=2)
    elif kind == "showers":
        if frame % 6 < 4:  # intermittent
            _fall(d, ox, oy, frame, (4, 6, 8) if night else (2, 5, 8),
                  RAIN, streak=2)
    elif kind == "heavysnow":
        _fall(d, ox, oy, frame, (3, 5, 7, 9) if night else (1, 3, 5, 7, 9),
              SNOW, speed=2)
    elif kind == "snow":
        _fall(d, ox, oy, frame, (4, 6, 8) if night else (2, 4, 6, 8), SNOW, speed=2)
    else:  # rain
        _fall(d, ox, oy, frame, (4, 6, 8) if night else (2, 4, 6, 8), RAIN,
              streak=2)


def draw_weather(d, w, h, code, temp_text, frame, is_day=1):
    """Icon + temperature as one group, centered so no space is wasted right."""
    icon_w = 10
    gap = 3
    text_w = d.measure_text(temp_text, 1)
    x0 = (w - (icon_w + gap + text_w)) // 2
    draw_icon(d, code, frame, ox=x0, oy=0, is_day=is_day)
    d.set_pen(d.create_pen(*WHITE))
    d.text(temp_text, x0 + icon_w + gap, TEXT_Y, scale=1)


# --- weather scenes (the dashboard's animated backdrop) ----------------------
# Every scene is stateless: element positions derive from `frame` via
# integer arithmetic (the draw_matrix discipline), so board and sim render
# identical pixels, nothing allocates per frame, and there is no field to
# fill — sparse bright content on the black matrix (a solid gradient field
# reads as gap-artifacts on LED-matrix, so the elements carry the scene).

_WMO = (  # weather_code groups; unknowns land on 'clouds' (a sane neutral)
    (range(0, 2), "clear"),
    (range(1, 4), "clouds"),   # 1-3: mostly cloudy to overcast
    ((45, 48), "fog"),
    ((51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82), "rain"),
    ((71, 73, 75, 77), "snow"),
    ((85, 86), "snow"),        # snow showers
    ((95, 96, 99), "storm"),
)

# the digits' band: rows the dashboard's overlays live in — scene pixels
# in this range draw dimmer, so the glyphs keep their contrast (_plot)
_BAND = (1, 9)

_STARS = tuple((7 + (i * 31) % 39, (i * 17) % 6, i * 5)   # (x, y, phase)
               for i in range(10))          # 10 twinkling star positions
_RAIN_C = (60, 160, 255)      # the rain drop ink (head + trail share it)
_STORM_C = (235, 235, 245)    # the lightning frame's near-white flash


def scene_for_code(code, is_day=1):
    """Map the open-meteo WMO weather_code to a scene id; `is_day` picks
    clear-day vs starfield night (the API supplies it with the code)."""
    for codes, scene in _WMO:
        if code in codes:
            if scene == "clear" and not is_day:
                return "night"
            return scene
    return "clouds"


def _plot(d, x, y, level, rgb):
    """One backdrop element pixel at brightness `level` (0..8, eighths of
    full ink). Rows inside the digits' band dim to 60 percent — the white
    clock glyphs keep their contrast against the moving rain."""
    if level <= 0 or y < 0 or x < 0:
        return
    if 1 <= y <= 9:
        level = (level * 3) // 4
    if level <= 0:
        return
    r, g, b = rgb
    pen = d.create_pen(r * level // 8, g * level // 8, b * level // 8)
    d.set_pen(pen)
    d.pixel(x, y)


def _draw_scene_clear(d, w, h, frame):
    # sun: 3-bulge disc top-right, alone on black (no field: sparse reads
    # clean on the matrix, and the ambient light does the sky's job)
    d.set_pen(d.create_pen(255, 200, 40))
    for x, y in ((w - 8, 0), (w - 9, 1), (w - 8, 1), (w - 7, 1),
                 (w - 8, 2), (w - 9, 3), (w - 7, 3), (w - 8, 4)):
        d.pixel(x, y)
    d.set_pen(d.create_pen(255, 236, 120))
    d.pixel(w - 8, 1)
    d.pixel(w - 8, 3)


def _draw_scene_night(d, w, h, frame):
    d.set_pen(d.create_pen(200, 215, 255))
    for x, y, phase in _STARS:  # each star twinkles on its own 6-frame beat
        if (frame + phase) % 6 < 4:
            d.pixel(x, y)


def _draw_scene_clouds(d, w, h, frame):
    # cloud wisps: blobs drifting right-to-left, wrapping; sparse on black
    for i, (x0, speed) in enumerate(((6, 1), (24, 2))):
        x = (x0 - frame * speed) % (w + 4) - 4
        for k in range(3):
            d.pixel(x + 3 + k, 1)
        for k in range(2):
            d.pixel(x + 3 + k // 2, 2)


def _draw_scene_rain(d, w, h, frame, n=14):
    # one falling drop per lane; subpixel position (eighth-px steps) so
    # the fall is fluid: a drop's ink splits across the two rows it
    # straddles (the head fades in as the tail fades out — no stepping).
    # Band rows draw dimmer (the digits live there — see _plot).
    for k in range(n):
        y8 = (k * 61 + frame * (3 + k % 3)) % (h * 8)
        r8 = y8 >> 3
        f = y8 & 7
        _plot(d, (k * 11) % w, r8, 8 - f, _RAIN_C)
        _plot(d, (k * 11) % w, r8 + 1, f, _RAIN_C)


def _draw_scene_snow(d, w, h, frame):
    # flakes: slow fall + a side-to-side drift, deterministic
    for i in range(18):
        y = (i * 37 + frame * (2 + i % 3)) % (h + 3)
        x = (i * 13 + (frame >> 1) * (1 if i % 2 else -1) + w) % w
        if 0 <= y < h:
            _plot(d, x, y, 8, (225, 235, 250))


def _draw_scene_fog(d, w, h, frame):
    # drifting dashes, two depths (a filled haze reads dead on the matrix;
    # sparse bands carry the mood without the field)
    d.set_pen(d.create_pen(96, 104, 120))
    for y, speed in ((2, 1), (5, 2), (8, 1)):
        x0 = (frame * speed + y * 9) % (w + 8) - 8
        d.rectangle(x0, y, x0 + 4, y)


def _draw_scene_storm(d, w, h, frame):
    _draw_scene_rain(d, w, h, frame, n=22)
    # lightning: a 3-frame full-field flash every 40 (a bright frame
    # carries the mood; the decay version read as noise)
    k = frame % 40
    if k < 3:
        d.set_pen(d.create_pen(*_STORM_C))
        d.rectangle(0, 0, w - 1, h)


SCENES = {
    "clear": _draw_scene_clear,
    "night": _draw_scene_night,
    "clouds": _draw_scene_clouds,
    "fog": _draw_scene_fog,
    "rain": _draw_scene_rain,
    "snow": _draw_scene_snow,
    "storm": _draw_scene_storm,
}


def draw_scene(d, w, h, scene, frame):
    """Paint one animated weather backdrop frame. Deterministic in
    `frame` (no clocks, no randomness): safe to call at any fps, and
    identical pixels on board and sim. `scene` is a key of SCENES."""
    SCENES[scene](d, w, h, frame)


# --- dashboard widgets --------------------------------------------------------
# The dashboard's right zone (cols WIDGET_X0..): one widget at a time,
# right-anchored, rotating on the caller's schedule while the clock stays
# put. Each widget carries its data in a plain dict; missing backing data
# means the widget is simply not in the rotation.

TEMP_COLD_C = 8    # at/below this the temp digit runs cold blue, else warm
TEMP_WARM = (255, 210, 140)   # matches draw_icon's sun/hi hue family
TEMP_COLD = (140, 200, 255)   # matches the icon's drizzle/frost hue family

TEMP_Y = 3  # the weather widget's temp row (3x5 face, rows 3..7)


def _widget_wx(d, w, h, widget, frame, dy=0):
    """Outside weather + temperature: the animated icon at the zone's left
    edge, temp right-flush in the 3x5 face (vertically centered). Big
    negative temps drop the degree sign rather than collide with the icon."""
    draw_icon(d, widget["code"], frame, ox=WIDGET_X0, oy=dy,
              is_day=widget.get("is_day", 1))
    temp_f = round(widget["temp_f"])
    s = "%d°" % temp_f
    if small_text_width(s) > w - (WIDGET_X0 + 11):
        s = "%d" % temp_f  # too wide with °: the icon keeps its columns
    tint = TEMP_COLD if temp_f <= TEMP_COLD_C else TEMP_WARM
    draw_small_text(d, w, h, s, w - small_text_width(s), TEMP_Y + dy, tint)


def _widget_hilo(d, w, h, widget, frame, dy=0):
    """Today's hi/lo forecast in two rows of the 3x5 face: warm amber over
    cold blue, right-flush."""
    hi = "%d°" % round(widget["hi"])
    lo = "%d°" % round(widget["lo"])
    draw_small_text(d, w, h, hi, w - small_text_width(hi), dy, HI)
    draw_small_text(d, w, h, lo, w - small_text_width(lo), 6 + dy, LO)


def _widget_co2(d, w, h, widget, frame, dy=0):
    """CO2: a small "CO2" label on top, the reading in the 3x5 face below
    (four digits = 15 px, fits the zone). The label carries the air-quality
    hue and the number white."""
    ppm = widget["ppm"]
    draw_small_text(d, w, h, "CO2", w - small_text_width("CO2"), dy,
                    co2_color(ppm))
    draw_small_text(d, w, h, "%d" % ppm, w - small_text_width("%d" % ppm),
                    6 + dy, WHITE)


WIDGETS = {
    "wx": _widget_wx,
    "hilo": _widget_hilo,
    "co2": _widget_co2,
}


def draw_widget(d, w, h, widget, frame, dy=0):
    """Paint one dashboard widget into the right zone, shifted dy rows down
    (the rotation's roll transition; rows pushed off the matrix clip).
    `widget` is a dict with a "kind" key of WIDGETS plus its data fields;
    `frame` drives the wx icon's animation (same tick as the backdrop
    scene)."""
    WIDGETS[widget["kind"]](d, w, h, widget, frame, dy)

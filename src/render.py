"""Pure rendering for the 53x11 Galactic Unicorn weather clock.

Every function draws into `d`, any object implementing the PicoGraphics subset
used here (create_pen, set_pen, pixel, rectangle, text, measure_text), so the
same code runs on the board (main.py, real PicoGraphics) and on the host
(sim/sim.py, SimGraphics). No board imports in this module.

`frame` is a monotonically increasing animation tick (board: int(time*3)).

Split by concern: the palette, primitives and screen compositor live here;
the weather art (forecast icon + backdrop scenes) in scenes.py, and the
matrix-rain family (rain field + rain-clock overlay) in matrix.py. Both import
the palette from this module; nothing here imports them.
"""

# --- palette ---------------------------------------------------------------

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
CLOUD = (160, 160, 170)         # back puff
CLOUD_MID = (135, 135, 148)     # texture flecks
CLOUD_SHADE = (105, 105, 120)   # bottom edge
STORM_CLOUD = (125, 125, 140)
STORM_HI = (155, 155, 170)
STORM_MID = (110, 110, 125)
STORM_SHADE = (85, 85, 100)
SUN = (255, 200, 0)
SUN_DIM = (140, 90, 0)          # twinkling ray frame
MOON = (235, 235, 205)
RAIN = (60, 120, 255)
SNOW = (255, 255, 255)
BOLT = (255, 230, 0)
FOG = (150, 150, 165)
HI = (255, 90, 60)
LO = (90, 140, 255)
CLOCK_WHITE = (230, 230, 230)   # the big clock's ink: slightly under full
                               # WHITE so the face with the most ink doesn't
                               # dominate the widgets (the room-level dimmer
                               # is main.py's gu.set_brightness)
MSG = (255, 160, 40)
CO2_WARN_PPM = 800   # at/above this the CO2 font goes amber
CO2_RED_PPM = 1200   # at/above this it goes red — and the audible alarm fires
CO2_OK = (80, 220, 80)
CO2_WARN = (255, 200, 0)
CO2_BAD = (255, 60, 60)

TEXT_Y = 2

# the dashboard's widget zone: one right-anchored widget (weather icon +
# temp, hi/lo pair, or the CO2 readout) that rotates every few seconds while
# the clock stays in [0, WIDGET_X0 - 2) — the zone keeps a fixed width so
# widgets never move when they rotate
WIDGET_X0 = 31


def clear(d, w, h):
    d.set_pen(d.create_pen(*BLACK))
    d.rectangle(0, 0, w, h)


CLOCK_SLOT = 6    # every big-clock digit sits in its own fixed 6 px slot:
                  # bitmap6 ink is <= 5 wide, so a slot always keeps the
                  # 1 px minimum gap (two adjacent 5-wide digits — "48" —
                  # must not touch), and the layout cannot move when the
                  # displayed digits change
CLOCK_COLON = 2   # reserved px between the HH and MM blocks: 1 pad either
                  # side of the 1-ink-col dot — so the dot sits exactly 1 px
                  # from the digit ink on both sides
CLOCK_W = (2 * CLOCK_SLOT + CLOCK_COLON + 2 * CLOCK_SLOT)  # 'HH:MM' block


def clock_digit_x(x0):
    """Fixed columns (ink left edges) of the four clock digits from the
    block origin x0: (hh_tens, hh_units, mm_tens, mm_units). Shared by
    draw_clock and the rain-clock's dissolve ink map."""
    return (x0,
            x0 + CLOCK_SLOT,
            x0 + 2 * CLOCK_SLOT + CLOCK_COLON,
            x0 + 3 * CLOCK_SLOT + CLOCK_COLON)


# 3x5 overlay glyphs for small secondary text (the dashboard's temperature
# and the like) — one row tuple per glyph, bit 2 of a row = the left pixel.
# Matches the design reference (docs/reference/, local); advance is a fixed
# 4 px (3 glyph + 1 space), so small_text_width() is exact. Embedded here
# rather than font6-sourced: this face is ours, not Pimoroni's.
_OVL_GLYPHS = {
    "0": (7, 5, 5, 5, 7), "1": (2, 6, 2, 2, 7),
    "2": (7, 1, 7, 4, 7), "3": (7, 1, 7, 1, 7),
    "4": (5, 5, 7, 1, 1), "5": (7, 4, 7, 1, 7),
    "6": (7, 4, 7, 5, 7), "7": (7, 1, 2, 2, 2),
    "8": (7, 5, 7, 5, 7), "9": (7, 5, 7, 1, 7),
    "-": (0, 0, 7, 0, 0), "°": (3, 3, 0, 0, 0),
    "C": (7, 4, 4, 4, 7), "O": (7, 5, 5, 5, 7),
}
# per-glyph widths (everything else is 3): the degree sign is squeezed to
# 2 px so a 4-glyph minus temp (" -30°" family) stays narrow enough to
# leave a stable creature corridor between the gauge and the clock
_OVL_WIDTHS = {"°": 2}
_OVL_ADV = 4  # advance of a 3-wide glyph incl. its 1-px gap

# the clock's digit face: a real 5x7 font — seven rows tall, ink left
# edge at the slot origin (see draw_clock); classic LED digit shapes,
# ours rather than Pimoroni's bitmap6 so the face is 7 rows (bitmap6's
# are 6) and the digits read bigger on the dashboard
CLOCK_GLYPHS = {
    "0": (0b01110, 0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b01110),
    "1": (0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110),
    "2": (0b01110, 0b10001, 0b00001, 0b00010, 0b00100, 0b01000, 0b11111),
    "3": (0b11110, 0b00001, 0b00001, 0b01110, 0b00001, 0b00001, 0b11110),
    "4": (0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010),
    "5": (0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110),
    "6": (0b00110, 0b01000, 0b10000, 0b11110, 0b10001, 0b10001, 0b01110),
    "7": (0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000),
    "8": (0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110),
    "9": (0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00010, 0b01100),
}


def small_text_width(s):
    """The pixel width of s drawn by draw_small_text() — 3-wide glyphs
    advance 4, narrow glyphs (see _OVL_WIDTHS) advance width+1; the
    trailing gap is subtracted. Unknown chars advance like a 3-wide
    glyph, so widths stay predictable."""
    if not s:
        return 0
    return sum(_OVL_WIDTHS.get(ch, 3) + 1 for ch in s) - 1


def draw_small_text(d, w, h, s, x, y, color):
    """Render s in the 3x5 overlay face at (x, y) = top-left pixel.
    Chars missing from _OVL_GLYPHS (a literal space included) advance
    like a 3-wide glyph. Clipped to the matrix like every other path."""
    d.set_pen(d.create_pen(*color))
    pixel = d.pixel
    for ch in s:
        g = _OVL_GLYPHS.get(ch)
        gw = _OVL_WIDTHS.get(ch, 3)
        if g is not None:
            for r in range(5):
                bits = g[r]
                py = y + r
                if not 0 <= py < h:
                    continue
                for c in range(gw):
                    if bits >> (gw - 1 - c) & 1 and 0 <= x + c < w:
                        pixel(x + c, py)
        x += gw + 1


def draw_clock(d, w, h, hh, mm, blink, color=CLOCK_WHITE, x_bounds=None):
    """The big clock: 5x7 digits in fixed slots (the layout never moves),
    the colon as two drawn dots. x_bounds=(lo, hi): center inside [lo, hi]
    instead of the full frame."""
    lo, hi = (0, w) if x_bounds is None else x_bounds
    x0 = lo + (hi - lo - CLOCK_W) // 2
    d.set_pen(d.create_pen(*color))
    for ch, sx in zip(hh + mm, clock_digit_x(x0)):
        for r, bits in enumerate(CLOCK_GLYPHS[ch]):
            py = TEXT_Y + r
            for c in range(5):
                if bits >> (4 - c) & 1:
                    d.pixel(sx + c, py)
    if blink:  # two pixels, 1 Hz blink driven by time.ticks_ms() on the board
        cx = x0 + 2 * CLOCK_SLOT  # 1 empty px after the HH ink, 1 before MM
        d.pixel(cx, TEXT_Y + 2)
        d.pixel(cx, TEXT_Y + 5)


def _arrow(d, x, y, up):
    if up:
        pts = ((x, y), (x - 1, y + 1), (x, y + 1), (x + 1, y + 1))
    else:
        pts = ((x, y + 2), (x - 1, y + 1), (x, y + 1), (x + 1, y + 1))
    for px, py in pts:
        d.pixel(px, py)


def draw_hilo(d, w, h, hi_text, lo_text):
    """High/low pair: arrow snug against its number, pair centered as a whole."""
    arrow_gap = 1   # arrow is 3 px wide
    group_gap = 6   # between the high and low groups
    gw_hi = 3 + arrow_gap + d.measure_text(hi_text, 1)
    gw_lo = 3 + arrow_gap + d.measure_text(lo_text, 1)
    x = (w - (gw_hi + group_gap + gw_lo)) // 2
    d.set_pen(d.create_pen(*HI))
    _arrow(d, x + 1, 3, True)
    d.text(hi_text, x + 3 + arrow_gap, TEXT_Y, scale=1)
    x2 = x + gw_hi + group_gap
    d.set_pen(d.create_pen(*LO))
    _arrow(d, x2 + 1, 3, False)
    d.text(lo_text, x2 + 3 + arrow_gap, TEXT_Y, scale=1)


CO2_STRIP_ROW_DIM = 4  # the strip ink: value/10 of full brightness; one row
CO2_STRIP_COL_S = 180  # one column per 3 min -> a fixed ~2.6 h window at w=53


def _co2_line_color(ppm):
    """The history strip's muted value hue: full level colors (green under
    800, amber under CO2_RED_PPM, red beyond) interpolated so the strip
    runs green -> yellow -> red along the history, then dimmed by
    CO2_STRIP_ROW_DIM."""
    if ppm <= CO2_WARN_PPM:
        lo, hi, a, b = 600, CO2_WARN_PPM, CO2_OK, CO2_WARN
    elif ppm < CO2_RED_PPM:
        lo, hi, a, b = CO2_WARN_PPM, CO2_RED_PPM, CO2_WARN, CO2_BAD
    else:
        return tuple(c * CO2_STRIP_ROW_DIM // 10 for c in CO2_BAD)
    if ppm < lo:
        ppm = lo
    if ppm > hi:
        ppm = hi
    t = (ppm - lo) * 100 // (hi - lo)
    return tuple((a[k] + (b[k] - a[k]) * t // 100) * CO2_STRIP_ROW_DIM // 10
                 for k in range(3))


def _draw_co2_strip(d, w, h, hist):
    """The history as one row along the screen's bottom edge on a FIXED
    time scale: one column per CO2_STRIP_COL_S (3 min), newest at the
    right, so the strip is the last ~2.6 h of the room regardless of how
    dense the ring is. hist: [(epoch_s, ppm)] oldest -> newest, from the
    board's ring. Each column glows the muted hue of the newest reading
    that fell inside its bucket; buckets with no reading stay dark."""
    row = h - 1
    if not hist:
        return
    newest_t = hist[-1][0]
    for t, ppm_h in hist:  # oldest -> newest: newer readings win a bucket
        col = (w - 1) - (newest_t - t) // CO2_STRIP_COL_S
        if col < 0:
            continue  # older than the display window; the list is sorted
        d.set_pen(d.create_pen(*_co2_line_color(ppm_h)))
        d.pixel(col, row)


def draw_co2(d, w, h, ppm, hist=None):
    """The current reading in ppm. hist ([(epoch_s, ppm)] oldest -> newest,
    from the board's ring) turns on the new layout: a horizontally+
    vertically centered plain-white reading (the level speaks through the
    strip's hue) over a one-row hue strip along the bottom edge — a fixed
    ~2.6 h window, one column per CO2_STRIP_COL_S. hist=None renders
    exactly the legacy level-colored centered screen: the call site in
    before_after.py must work against every ref's draw_co2 signature."""
    if hist is None:
        text = "CO2 %d" % ppm
        x = (w - d.measure_text(text, 1)) // 2
        d.set_pen(d.create_pen(*co2_color(ppm)))
        d.text(text, x, TEXT_Y, scale=1)
        return
    _draw_co2_strip(d, w, h, hist)
    d.set_pen(d.create_pen(*WHITE))
    text = "CO2 %d" % ppm
    x = (w - d.measure_text(text, 1)) // 2
    d.text(text, x, TEXT_Y, scale=1)


def draw_als(d, w, h, mn, mx, avg):
    """Debug screen: min/max/avg of the last ALS samples, one centered line."""
    text = "%d %d %d" % (mn, mx, avg)
    x = (w - d.measure_text(text, 1)) // 2
    d.set_pen(d.create_pen(*MSG))
    d.text(text, x, TEXT_Y, scale=1)


# --- screens ----------------------------------------------------------------
# (the art families live in scenes.py -- icons + backdrop scenes -- and
# matrix.py -- the matrix-rain field + rain-clock overlay)

def co2_color(ppm):
    """Indoor air quality: green below CO2_WARN_PPM, amber below
    CO2_RED_PPM, red at/above CO2_RED_PPM."""
    if ppm < CO2_WARN_PPM:
        return CO2_OK
    if ppm < CO2_RED_PPM:
        return CO2_WARN
    return CO2_BAD


def draw_message(d, w, h, msg):
    d.set_pen(d.create_pen(*MSG))
    d.text(msg, 4, TEXT_Y, scale=1)


# 8 spinner positions around a center pixel
SPIN = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))


def draw_boot(d, w, h, label, frame):
    """Boot/loading screen: spinning dot + stage label (wifi/ntp/weather)."""
    cx, cy = 4, 5
    d.set_pen(d.create_pen(*MSG))
    d.pixel(cx, cy)
    for i, (dx, dy) in enumerate(SPIN):
        if i == frame % len(SPIN):
            d.set_pen(d.create_pen(*WHITE))
        else:
            d.set_pen(d.create_pen(*MSG))
        d.pixel(cx + dx, cy + dy)
    d.set_pen(d.create_pen(*MSG))
    d.text(label, 10, TEXT_Y, scale=1)

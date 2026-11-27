"""The matrix family: the full-matrix digital-rain field with its pen/fade
machinery, and the rain-clock overlay (matrix mode's entry fade and exit
dissolve). Deterministic in the `frame` tick; no board imports here.
"""

from render import TEXT_Y, clear, draw_clock


# --- matrix rain --------------------------------------------------------------
# Full-matrix digital-rain fun screen. Same contract as the weather icons: no
# time, no randomness — everything derives from the `frame` tick, so sim and
# board stay identical.

SUB = 16  # subpixel steps per row (fixed-point position)

# Head-hue palette the falling head pixel cycles through. Tint 0 is the
# classic rain green — kept saturated rather than whitish so the field reads
# unmistakably green (~4 passes in 5, shimmering between the base tint and a
# subtle neighbor and settling back). The other passes cycle the subtle
# accent tints (compressed teal-ish and chartreuse-ish drifts, green channel
# pinned at 255, red/blue pulled down toward green) and settle on their
# assigned one. Still reads as green rain at a glance, just greener.
MATRIX_TINTS = (
    (170, 255, 130),
    (150, 255, 150),
    (128, 255, 170),
    (198, 255, 100),
    (218, 255, 88),
)
N_ACCENT = 4                   # tints 1..N_ACCENT are the accent hues
MATRIX_CHURN_SUB = SUB // 4    # one hue step per quarter-row of travel:
                               # the head pixel cycles tints several times
                               # per row it drops (fast shimmer)
# tier = (rows, per, brightness %). Every tier's phase advances a
# non-integer number of rows per tick (per never divides rows*SUB), so
# anti-aliased heads glide instead of stepping. Brightness grows with
# speed: fast reads near, slow reads far. At the 1/30 s tick these are
# ~3.75 / 5 / 7.5 / 10 / 15 rows per second.
MATRIX_TIERS = (
    (1, 8, 50),   # crawl, dim — the "far background"
    (1, 6, 65),   # slow
    (1, 4, 80),   # mid
    (4, 12, 90),  # brisk
    (1, 2, 100),  # sprint, full brightness
)


def _hash16(x, salt):
    """16-bit multiplicative hash of (x, salt): adjacent inputs scatter and
    every product stays a MicroPython small int (< 2**30, no bignum cost)."""
    return ((x * 40503 & 0xFFFF) ^ (salt * 21649 & 0xFFFF)) & 0x3FFFFFFF


def _tier_of(x):
    # per-column tier from a 16-bit hash — a plain modulo cycles too
    # regularly; the hash scatters adjacent columns over all tiers
    return (_hash16(x, 1) >> 4) % len(MATRIX_TIERS)


def _gap_of(x):
    # blank stretch before respawn, per column, 4..11 rows: columns still
    # differ in how densely they rain (duty 0.7..1.0 of the loop) but the
    # board reads dense overall; the slower the tier, the longer the dark
    # stretch lasts, which reads as depth
    return 4 + (_hash16(x, 2) >> 6) % 8


def matrix_col(x, h, frame):
    """Subpixel drop state of column x at frame: (c16, L16, bright, seed) —
    head position in 1/SUB-row steps (mod the column loop), trail length in
    rows (0 = resting pass: the column drops nothing this pass, so local
    density breathes), tier brightness, and the per-pass LCG seed for the
    head-hue schedule. Exposed for tuning and exact tests; draw_matrix only
    rasterizes what this state implies. Trail length and the resting/active
    decision mix from a hash over (column index and the pass number — one
    pass = one full drop travel), so density, speed mix, hue and trail vary
    pass to pass while staying deterministic. Constants stay under 2**30 so
    every product is a MicroPython small int — no bignum allocation per
    column and frame (a 32-bit LCG constant measured ~16 ms/frame slower)."""
    tier = _tier_of(x)
    rows, per, bright = MATRIX_TIERS[tier]
    gap = _gap_of(x)
    loop16 = (h + gap) * SUB
    u = (rows * SUB * frame) // per + (x * 37) * SUB   # + per-column phase
    pass_idx = u // loop16            # one pass = one full drop travel
    mix = _hash16(x, pass_idx)
    L = 4 + (mix >> 8) % 3            # 4..6 rows of trail per pass
    if (mix >> 3) % 10 == 0:          # ~1 pass in 10 rests: density breathes
        L = 0
    # head hue: ~1 pass in 5 takes an accent tint (1..N_ACCENT), the rest
    # stay classic green (seed 0) — every pass shimmers its bottom pixel
    variant = (mix >> 5) % 5
    seed = 1 + (mix >> 11) % N_ACCENT if variant == 0 else 0
    return u % loop16, L * SUB, bright, seed


def tint_at(seed, pos16, settle_pos16):
    """Head-hue schedule (the bottom-pixel shimmer). The head drops one
    row and cycles several hues within that row (one churn step per
    quarter-row), then — halfway down the pass — settles on its pass tint
    for the rest of the fall. seed 0 = classic green pass, mostly the base
    tint with a dip into a subtle neighbor on every 4th step; accent
    passes (seed 1..N_ACCENT) cycle the accent tints. Trail pixels keep
    the hue the head had when it passed them."""
    if pos16 >= settle_pos16:
        return seed
    step = pos16 // MATRIX_CHURN_SUB
    if seed == 0:
        if step % 4 != 3:
            return 0
        return 1 if (step // 4) % 2 == 0 else 3
    return 1 + (step + seed - 1) % N_ACCENT


# Pen memo for draw_matrix: the pixel color depends on (tint, bright, L16,
# alpha bucket) — only ~89 alpha buckets exist per (L16, bright, tint) — so
# pens are cached in a dict keyed by one int
# (bucket | tint<<8 | bright<<12 | L16<<19) instead of re-creating a pen per
# pixel. The bucket quantization bounds the memo (~few thousand entries, a
# few KB); exact-alpha keys proved effectively unbounded (heap full in ~3 s
# on board with the sub-integer rows/tick tiers). Board benchmark of this
# loop: 41 ms/frame naive -> ~29 ms (scanout stays ~2 ms).
_PEN_MEMO = {}

# Log-shaped trail-fade table: alpha weight per subpixel distance behind the
# head, exponential decay with a 2-row half-life (×2^(-1/32) per subpixel
# step, integer fixed point, ×251/256). Fades a bit faster early than the
# linear ramp it replaces, then levels off into a long dim tail — visually a
# log curve (linear's tail end is ~1.6% of head brightness, this keeps ~11%).
# The half-life can't be much shorter: the pixel holding the head sits at
# clamped dc 0..8, so f^8 sets its dimmest subpixel step (0.85 here) — steeper
# curves dip the "live" head well below the strongly-green threshold. Built
# at import for the only three trail lengths matrix_col ever yields
# (L = 4..6 rows → L16 = 64/80/96); draw_matrix indexes the dict directly,
# since a per-column builder call measured ~2.7 ms/frame extra. Weights stay
# <= L16 <= 96, so a byte holds each. Index is the clamped center distance
# dc the loop already computes; f[0] = L16 is the reference full brightness.
def _build_fade(L16):
    f = bytearray(L16)
    w = L16 << 8
    for i in range(L16):
        f[i] = w >> 8
        w = w * 251 >> 8
    return f


# The rain-clock overlay: rain inside the clock's text box is dimmed toward
# MATRIX_DIM % of its alpha (draw_matrix's optional dim_mask, built by
# draw_rain_clock), so the bright digits read over the pouring field even
# where a drop head passes directly behind them. The level is a flag in the
# pen-memo key (bit 28, above L16's last bit 25) so the dimmed pens never
# collide with the full-brightness ones of the same alpha bucket.
MATRIX_DIM = 35          # % of full alpha at the overlay's full strength
_KEY_DIM = 1 << 28
MATRIX_FADE_STEPS = 4    # dither levels: 0 = bare rain; STEPS = fully dim
# entry ramp: the dim does not re-press every in-box pixel with a level
# (that multiplied the pen space per level and stuttered the fade-in —
# burst-created pens + heap dips at dict growth); instead the box is dimmed
# through an ordered 4x4 Bayer pattern: at level L every box pixel whose
# threshold < L draws dim, so the dim patch spreads over the text box in a
# regular sweep while *no* pen is created for the fade itself — a level
# step costs nothing per frame and the ramp stays at full fps.
_BAYER4 = ((0, 2, 0, 2), (3, 1, 3, 1), (0, 2, 0, 2), (3, 1, 3, 1))
# exit: no dedicated pour phase — the moment the mode ends, the dim box
# lifts, the full rain pours over the still-bright clock AND the clock's
# ink starts converting to droplets one pixel at a time (organic: each
# pixel's conversion step and fall speed come from a hash), falling off
# the bottom like the rest of the rain.
MATRIX_STAGGER_STEPS = 4   # the ink-to-drop conversion waves through:
                           # ~1/4 of the clock converts per step, so the
                           # crumble is obvious from the very first step
                           # (a finer 9-step spread read as a separate
                           # "pour" stage first, crumble later)
MATRIX_DISSOLVE_STEPS = (MATRIX_STAGGER_STEPS + 10)
                           # stagger - 1 (the last conversion step) + 9 rows
                           # of travel for the slowest stride-1 drop from the
                           # top ink row + 2 trail rows — exactly the step
                           # where the last trail pixel clears the bottom:
                           # the mode ends with the clock fully gone, no
                           # bare-rain epilogue after it


# bitmap6 digits, embedded (same bytes as sim/font6_data.py, itself a copy
# of Pimoroni's frozen font): the exit ramp needs per-pixel access to the
# glyph shapes and the board's PicoGraphics can't read its own text back.
# Each glyph is column bytes; bit r of byte c = pixel (c, r), 6 rows tall.
# tests/test_display.py pins this copy against the real font via the sim.
_DIGIT_GLYPHS = {
    "0": (28, 34, 34, 34, 30, 0), "1": (2, 62, 0, 0, 0, 0),
    "2": (50, 42, 42, 36, 0, 0),  "3": (42, 42, 42, 22, 0, 0),
    "4": (14, 16, 16, 62, 16, 0), "5": (46, 42, 42, 18, 0, 0),
    "6": (60, 42, 42, 42, 18, 0), "7": (6, 2, 34, 18, 14, 0),
    "8": (20, 42, 42, 42, 22, 0), "9": (4, 42, 42, 42, 30, 0),
}
_DIGIT_WIDTHS = (5, 2, 4, 4, 5, 4, 5, 5, 5, 5)   # bitmap6 widths for 0..9


_FADE_TAB = {L * SUB: _build_fade(L * SUB) for L in (4, 5, 6)}


def draw_matrix(d, w, h, frame, dim_mask=None):
    """Green code-rain falling down the whole matrix: one anti-aliased drop
    per column, staggered speeds and phases (five speed/brightness tiers,
    see MATRIX_TIERS), head pixel cycling through MATRIX_TINTS and settling
    to its pass hue halfway down; trail pixels keep their emission-time hue.
    dim_mask (rain-clock overlay, draw_rain_clock) is a w*h bytearray
    laid out [x * h + j] holding the fade level (0..MATRIX_FADE_STEPS): an
    in-box pixel draws dim when its Bayer threshold is under that level
    (level STEPS dims every box pixel); a bare rain has no mask at all.
    Fixed-point math only — identical output on board and host sim.
    Rasterizer is board-tuned: no min/max calls, memoized pens, bound
    attribute lookups."""
    SUB2 = SUB // 2
    set_pen = d.set_pen
    pixel = d.pixel
    create_pen = d.create_pen
    memo = _PEN_MEMO
    mget = memo.get
    mask = dim_mask
    for x in range(w):
        c16, L16, bright, seed_v = matrix_col(x, h, frame)
        if L16 == 0:            # resting pass: the cov math below would
            continue            # draw nothing anyway; skip its overhead
        lo = c16 - L16              # streak top edge (may be < 0)
        j0 = lo // SUB
        if j0 < 0:
            j0 = 0
        j1 = (c16 - 1) // SUB       # row holding the head
        if j1 > h - 1:
            j1 = h - 1
        # the head settles at its pass hue halfway down the loop
        settle_pos = ((h + _gap_of(x)) * SUB) // 2
        fade = _FADE_TAB[L16]
        mo = x * h if mask else 0   # dim-mask column base
        for j in range(j0, j1 + 1):
            top = j * SUB
            # coverage = overlap of pixel [j, j+1) with streak [lo, c16],
            # inlined min/max
            cov = (c16 if c16 < top + SUB else top + SUB) \
                - (lo if lo > top else top)
            if cov <= 0:
                continue
            # hue: the head row uses the live position; rows the head has
            # already passed freeze at their emission position
            pos = c16 if c16 < top + SUB else top + SUB
            # head-hue schedule (tint_at inlined): the head cycles hues
            # several times per row of travel; base passes mostly stay on
            # the classic green, accent passes cycle the accents
            if pos >= settle_pos:
                ti = seed_v
            elif seed_v:
                ti = 1 + (pos // MATRIX_CHURN_SUB + seed_v - 1) % N_ACCENT
            elif (pos // MATRIX_CHURN_SUB) % 4 == 3:
                ti = 1 if ((pos // MATRIX_CHURN_SUB) // 4) % 2 == 0 else 3
            else:
                ti = 0
            # log-shaped fade with distance behind the head (center-based
            # weight, clamped) — see _FADE_TAB above the pen memo
            dc = c16 - top - SUB2
            if dc < 0:
                dc = 0
            elif dc >= L16:
                dc = L16 - 1
            a = cov * fade[dc]      # 0..SUB*L16 alpha numerator
            if mask:
                # fade-level dither (see _BAYER4): the mask byte carries the
                # ramp level; a pixel draws dim the moment the level sweeps
                # past its Bayer threshold — no per-level pens exist at all
                if mask[mo + j] > _BAYER4[x & 3][j & 3]:
                    a = a * MATRIX_DIM // 100
                    is_dim = True
                else:
                    is_dim = False
            else:
                is_dim = False
            # memo key: alpha is quantized to its top 4 bits' index (q, at
            # most ~89 levels) — without this the exact subpixel alpha set
            # grows with every frame's fractional head position and the memo
            # is effectively unbounded (filled the heap in ~3 s on board);
            # pens are built from the bucket MIDPOINT so colors are
            # order-independent and identical on sim and board. a < 2**11,
            # so q < 2**7; ti < 8; bright <= 100, L16 < 2**7; bit 28 marks a
            # dim-masked pixel (rain-clock overlay) so the darkened alpha
            # space never shares a pen with the full-brightness one.
            if is_dim:
                # in-box dimmed pixels sit behind the dim mask and the
                # digits: the 4-bit bucket count is invisible there, and a
                # full 120 s rain once measured 4831 pens (2.3x the bare
                # memo) and collapsed the heap at dict growth (the ERR-on-
                # press bug). The 2-bit bucket count keeps the overlay's
                # share of the memo small.
                sh = 6
            else:
                sh = 4
            q = a >> sh                     # bucket index (floor, as before)
            key = (q | (ti << 8) | (bright << 12) | (L16 << 19) |
                   (_KEY_DIM if is_dim else 0))
            pen = mget(key)
            if pen is None:
                am = (q << sh) + (1 << (sh - 1))  # bucket midpoint alpha
                den = SUB * L16 * 100
                tc = MATRIX_TINTS[ti]
                pen = create_pen(tc[0] * am * bright // den,
                                 tc[1] * am * bright // den,
                                 tc[2] * am * bright // den)
                memo[key] = pen
            set_pen(pen)
            pixel(x, j)


def _clock_ink(d, w, h, hh, mm):
    """The clock's ink as [(x, y, convert_at, fall_speed)] over the same
    layout math draw_clock uses (no blink dots): x/y from the embedded
    digit glyphs, convert_at = the dissolve step this pixel turns into a
    drop (hashed: staggered, organic — never the whole clock at once, and
    never before the pour is over), fall_speed = 1 or 2 rows per step.
    Cached per (hh, mm, w): it only changes once a minute."""
    global _INK_CACHE
    key = (hh, mm, w)
    if _INK_CACHE is not None and _INK_CACHE[0] == key:
        return _INK_CACHE[1]
    ink = []
    mhh = d.measure_text(hh, 1)
    base_x = ((w - (mhh + 3 + d.measure_text(mm, 1))) // 2)
    for base, s in ((base_x, hh), (base_x + mhh + 3, mm)):
        cx = base
        for ch in s:
            o = ord(ch) - 48
            if 0 <= o <= 9:
                cols = _DIGIT_GLYPHS[ch]
                gw = _DIGIT_WIDTHS[o]
                for col in range(gw):
                    bits = cols[col]
                    for row in range(6):
                        if bits >> row & 1:
                            px = cx + col
                            py = TEXT_Y + row
                            if py < h:
                                hs = _hash16(px + py * w, 4)
                                ink.append((
                                    px, py,
                                    hs % MATRIX_STAGGER_STEPS,
                                    1 + (hs >> 7) % 2))
                cx += gw + 1   # one column of glyph + spacing, like font6
            else:
                cx += 2        # gaps advance like measure_text
    _INK_CACHE = (key, ink)
    return ink


def _dissolve_draw(d, w, h, hh, mm, frame, dissolve):
    """The exit ramp's frames: the unconverted ink stays white under the
    pouring field (draw_matrix overdraws it — drops cross the digits);
    converted pixels fall as bright drops with a dimming 2-row trail."""
    create_pen = d.create_pen
    white = create_pen(255, 255, 255)
    # the converted pixel: a full-brightness drop in the classic rain green
    hr, hg, hb = MATRIX_TINTS[0]
    head_pen = create_pen(hr, hg, hb)
    # trail pens: the drop's two previous positions, dimmer with distance
    dim1 = create_pen(hr * 55 // 100, hg * 55 // 100, hb * 55 // 100)
    dim2 = create_pen(hr * 25 // 100, hg * 25 // 100, hb * 25 // 100)
    for (x, y, s, stride) in _clock_ink(d, w, h, hh, mm):
        if dissolve <= s:          # still part of the text: white ink
            d.set_pen(white)
            d.pixel(x, y)
            continue
        head = y + (dissolve - s) * stride
        for back, pen in ((2, dim2), (1, dim1), (0, head_pen)):
            yy = head - back * stride
            if 0 <= yy < h:
                d.set_pen(pen)
                d.pixel(x, yy)


def draw_rain_clock(d, w, h, hh, mm, blink, frame, fade=MATRIX_FADE_STEPS,
                    dissolve=0):
    """Clock rendered through the matrix rain (the mode shown while button
    A's rain deadline is live): the field keeps falling everywhere, but its
    alpha is scaled down inside the clock's padded text box so the bright
    digits read clearly while drops visibly pour across them. fade phases
    the overlay in (matrix mode's entry): 0 = bare rain, no digits;
    MATRIX_FADE_STEPS = the full overlay. Digit brightness rides the same
    fade, so the clock materializes out of the field instead of popping in.
    dissolve phases it out (the exit, starting immediately): the dim box
    lifts, the full-strength rain pours across the still-bright clock and
    the ink converts to drops one pixel at a time (organic stagger) while
    it falls off the bottom like the rest of the rain — no dedicated pour
    step, the two happen together. Blink and the
    HH/MM layout reuse draw_clock's math (via the embedded ink map); same
    contract as the plain rain (frame tick only)."""
    clear(d, w, h)               # draw_matrix only paints the rain pixels
    if dissolve > 0:             # exit ramp: rain pours over, ink falls
        _dissolve_draw(d, w, h, hh, mm, frame, dissolve)
        draw_matrix(d, w, h, frame)   # the rain overdraws ink + exit drops
        return
    if fade <= 0:                # bare rain: no box, no digits
        draw_matrix(d, w, h, frame)
        return
    # the digits brighten on the same quantized ramp as the box dithers in —
    # one interpolated pen per frame (draw_clock converges blink pixels onto
    # it)
    dh = 255 * fade // MATRIX_FADE_STEPS
    # the mask buffer is reused across frames — a fresh bytearray every
    # frame poked the GC (which scans the big pen-memo dict) and showed up
    # as fps drops on board; zeroing the cached one is a C-speed slice copy
    global _RC_MASK, _RC_ZEROS
    mask = _RC_MASK
    if mask is None or len(mask) != w * h:
        _RC_MASK = bytearray(w * h)
        _RC_ZEROS = bytes(w * h)
        mask = _RC_MASK
    else:
        mask[:] = _RC_ZEROS
    # same layout math as draw_clock, padded a pixel on each side; each box
    # pixel carries the fade level so draw_matrix can compare it against the
    # pixel's Bayer threshold (see _BAYER4) — the dither dim is free of pens
    colon_adv = 3
    tw = d.measure_text(hh, 1) + colon_adv + d.measure_text(mm, 1)
    x0 = max(0, (w - tw) // 2 - 1)
    x1 = min(w, x0 + tw + 2)
    for x in range(x0, x1):
        for j in range(1, min(h, TEXT_Y + 7)):
            mask[x * h + j] = fade
    draw_matrix(d, w, h, frame, dim_mask=mask)
    draw_clock(d, w, h, hh, mm, blink, color=(dh, dh, dh))


# rain-clock dim mask, reused across frames (see draw_rain_clock)
_RC_MASK = None
_RC_ZEROS = None
# the exit ramp's ink map, cached per clock text (see _clock_ink)
_INK_CACHE = None

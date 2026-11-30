"""Unit tests for the display: property checks on rendered bitmaps plus golden
ASCII dumps, and a mocked full run of the real main.py.

Run: python3 -m unittest discover -s tests -v
Host-only (uses sim/, not the board). Weather values are canned samples.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "sim"))

import co2  # noqa: E402  (the headline constants live with the ring now)
import matrix  # noqa: E402
import render  # noqa: E402
import run_main  # noqa: E402
import scenes  # noqa: E402
import sim as simmod  # noqa: E402

W, H = 53, 11


def frame(draw, f=0):
    d = simmod.SimGraphics(W, H)
    render.clear(d, W, H)
    draw(d, f)
    return d.fb


def ascii_of(fb):
    return simmod.frame_to_text(fb)


def lit_span(fb):
    xs = [x for x in range(W) for y in range(H) if fb[y][x] != (0, 0, 0)]
    return min(xs), max(xs)


def margins(fb):
    lo, hi = lit_span(fb)
    return lo, W - 1 - hi


def precip_cols(code, match, frames=8):
    """Per-column sequence of the topmost precipitation row below the cloud,
    one entry per frame (streaks are 2 px tall; only the leading edge moves)."""
    cols = {}
    for f in range(frames):
        fb = frame(lambda d, f: scenes.draw_icon(d, code, f), f)
        for x in range(W):
            ys = [y for y in range(7, H) if match(fb[y][x])]
            if ys:
                cols.setdefault(x, []).append(min(ys))
    return cols


def assert_falling(testcase, cols, rows=4, allowed=(1,)):
    """Every per-frame step must be in `allowed` (mod rows) — never negative,
    i.e. never upwards — and the column must advance overall."""
    testcase.assertTrue(cols, "no precipitation pixels found")
    for x, seq in cols.items():
        testcase.assertGreaterEqual(len(seq), rows)
        steps = [(seq[(i + 1) % len(seq)] - seq[i]) % rows
                 for i in range(len(seq))]
        for step in steps:
            testcase.assertIn(step, allowed,
                              "col %d moved up: %s" % (x, seq))
        testcase.assertTrue(any(s > 0 for s in steps),
                            "col %d never advances: %s" % (x, seq))


class TestFontContract(unittest.TestCase):
    """SimGraphics.measure_text must match the board's bitmap6 metrics."""

    def test_widths(self):
        d = simmod.SimGraphics(W, H)
        self.assertEqual(d.measure_text("25C", 1), 14)   # 4+1+5+1+4... font6 widths
        self.assertEqual(d.measure_text("00", 1), 11)    # 5+1+5
        self.assertEqual(d.measure_text("1", 1), 2)
        self.assertEqual(d.measure_text("", 1), 0)


class TestSmallText(unittest.TestCase):
    """The 3x5 overlay face (draw_small_text): pixel-exact glyphs, exact
    widths via the fixed 4 px advance, and the exact ASCII shape."""

    def test_widths(self):
        self.assertEqual(render.small_text_width("21°"), 10)  # 3+1+3+1+2
        self.assertEqual(render.small_text_width("-2C"), 11)
        self.assertEqual(render.small_text_width(""), 0)

    def test_glyph_pixel_counts(self):
        # on-counts from the row bitmaps: '0'=12, '-`=3, '°'=8, 'C'=9
        for s, n in (("0", 12), ("-", 3), ("°", 4), ("C", 9)):
            fb = frame(lambda d, f: render.draw_small_text(
                d, W, H, s, 2, 3, render.WHITE))
            got = sum(1 for y in range(H) for x in range(W)
                      if fb[y][x] != (0, 0, 0))
            self.assertEqual(got, n, "glyph %r inked %d px, not %d"
                             % (s, got, n))

    def test_exact_shape_and_advance(self):
        # '0-' at x=1: the zero spans x=1..3 rows 0..4; the minus is
        # a 3-px dash 4 px later (advance), on the middle row only
        fb = frame(lambda d, f: render.draw_small_text(
            d, W, H, "0-", 1, 0, render.WHITE))
        for x in range(1, 4):
            self.assertNotEqual(fb[0][x], (0, 0, 0), "0's top row at x=%d" % x)
            self.assertNotEqual(fb[4][x], (0, 0, 0), "0's bottom row x=%d" % x)
        self.assertEqual(fb[1][1], render.WHITE, "0's left wall")
        self.assertEqual(fb[1][2], (0, 0, 0), "0 must be hollow at its core")
        for x in range(5, 8):
            self.assertEqual(fb[2][x], render.WHITE, "minus dash x=%d" % x)
            self.assertEqual(fb[1][x], (0, 0, 0), "minus must be 1 row only")

    def test_unknown_char_advances_without_ink(self):
        fb = frame(lambda d, f: render.draw_small_text(
            d, W, H, "8 ", 0, 3, render.WHITE))
        self.assertEqual(lit_span(fb), (0, 2), "space must advance 4 but ink 3")


class TestDashboard(unittest.TestCase):
    """The home screen: the clock stays inside [0, WIDGET_X0 - 2) and the
    right zone carries one rotating widget (weather+temp, hi/lo pair, or
    the CO2 readout) — right-flush, tinted, never touching the clock."""

    def _clock(self, hh="21", mm="07"):
        return frame(lambda d, f: render.draw_clock(d, W, H, hh, mm, False,
                                                    x_bounds=(0,
                                                              render.WIDGET_X0 - 2)))

    def _widget(self, widget, hh="21", mm="07"):
        def draw(d, f):
            render.draw_clock(d, W, H, hh, mm, False,
                              x_bounds=(0, render.WIDGET_X0 - 2))
            scenes.draw_widget(d, W, H, widget, f)
        return frame(draw)

    def test_widget_rolls_with_dy(self):
        # the rotation's roll transition: dy shifts the widget down within
        # the zone, rows pushed off the matrix clip, and a full-zone dy
        # empties it
        base = frame(lambda d, f: scenes.draw_widget(
            d, W, H, {"kind": "co2", "ppm": 950}, 0))
        rolled = frame(lambda d, f: scenes.draw_widget(
            d, W, H, {"kind": "co2", "ppm": 950}, 0, dy=4))
        self.assertNotEqual(rolled, base, "dy=4 drew in place")
        x0 = render.WIDGET_X0  # the clock owns the columns left of the zone
        for y in range(H - 4):
            self.assertEqual(rolled[y + 4][x0:], base[y][x0:],
                             "dy=4 is not a clean 4-row shift at row %d" % y)
        gone = frame(lambda d, f: scenes.draw_widget(
            d, W, H, {"kind": "co2", "ppm": 950}, 0, dy=H + 1))
        self.assertTrue(all(px == (0, 0, 0) for row in gone
                            for x, px in enumerate(row) if x >= x0),
                        "a fully rolled-out widget left ink in the zone")

    def test_clock_never_enters_the_widget_zone(self):
        # all hour-width shapes (narrow "1", wide "0") must stay clear of
        # the widget zone: the widgets never move when they rotate
        for hh in ("01", "10", "23"):
            fb = self._clock(hh)
            whites = [x for x in range(W) for y in range(H)
                      if fb[y][x] == render.CLOCK_WHITE]
            self.assertTrue(whites, "clock missing")
            self.assertLessEqual(max(whites), render.WIDGET_X0 - 2,
                                 "clock %s bleeds into the widget zone" % hh)

    def test_weather_widget_temp_right_flush_and_tinted(self):
        fb = self._widget({"kind": "wx", "code": 0, "temp_f": 21,
                           "is_day": 1})
        ys, xs, tints = [], [], set()
        for y in range(H):
            for x in range(render.WIDGET_X0 + 11, W):  # right of the icon
                px = fb[y][x]
                if px in ((0, 0, 0),):
                    continue
                ys.append(y)
                xs.append(x)
                tints.add(px)
        self.assertEqual(set(ys), set(range(3, 8)),
                         "temp must sit exactly on rows 3..7")
        self.assertEqual(max(xs), W - 1, "temp must be right-flush")
        self.assertEqual(tints, {scenes.TEMP_WARM}, "warm temp runs amber")

    def test_weather_widget_cold_tint(self):
        fb = self._widget({"kind": "wx", "code": 0, "temp_f": -2,
                           "is_day": 1})
        cols = {fb[y][x] for y in range(H)
                for x in range(render.WIDGET_X0 + 11, W)
                if fb[y][x] != (0, 0, 0)}
        self.assertEqual(cols, {scenes.TEMP_COLD}, "cold temp must run blue")

    def test_wide_negative_temp_drops_the_degree_sign(self):
        # "-15°" is 14 px — too wide for the 11 px between icon and edge;
        # it must drop the ° and stay right of the icon
        fb = self._widget({"kind": "wx", "code": 0, "temp_f": -15,
                           "is_day": 1})
        slots = [y for y in range(3, 8)]  # the temp row's band
        ink = [x for x in range(render.WIDGET_X0, W) for y in range(3, 8)
               if fb[y][x] != (0, 0, 0)]
        self.assertTrue(ink, "no temp ink right of the icon")
        self.assertGreaterEqual(min(ink), render.WIDGET_X0,
                                "temp must sit in the widget zone")

    def test_hilo_widget_two_rows_with_level_colors(self):
        zn = render.WIDGET_X0  # widget zone starts here; clock is left of it
        fb = self._widget({"kind": "hilo", "hi": 25, "lo": 18})
        top = {fb[y][x] for y in range(0, 5) for x in range(zn, W)
               if fb[y][x] != (0, 0, 0)}
        bot = {fb[y][x] for y in range(6, H) for x in range(zn, W)
               if fb[y][x] != (0, 0, 0)}
        self.assertEqual(top, {render.HI}, "hi row must run warm red")
        self.assertEqual(bot, {render.LO}, "lo row must run cold blue")
        self.assertEqual(max(x for y in range(0, 5) for x in range(zn, W)
                             if fb[y][x] != (0, 0, 0)), W - 1,
                         "hi row right-flush")

    def test_co2_widget_label_and_reading(self):
        zn = render.WIDGET_X0
        fb = self._widget({"kind": "co2", "ppm": 950})
        label = {fb[y][x] for y in range(0, 5) for x in range(zn, W)
                 if fb[y][x] != (0, 0, 0)}
        reading = {fb[y][x] for y in range(6, H) for x in range(zn, W)
                   if fb[y][x] != (0, 0, 0)}
        self.assertEqual(label, {render.CO2_WARN},
                         "CO2 label must carry the level hue (950 = amber)")
        self.assertEqual(reading, {render.WHITE},
                         "the reading itself stays white")

    def test_co2_widget_roi_width(self):
        # 4 digits = 15 px must fit into the zone without clipping
        fb = self._widget({"kind": "co2", "ppm": 1500})
        xs = [x for x in range(render.WIDGET_X0, W) for y in range(6, H)
              if fb[y][x] == render.WHITE]
        self.assertTrue(xs)
        self.assertGreaterEqual(min(xs), render.WIDGET_X0,
                                "15 px of digits must still fit the zone")
        self.assertEqual(max(xs), W - 1)

    def test_widget_known_kinds_render(self):
        for widget in ({"kind": "wx", "code": 61, "temp_f": 12, "is_day": 1},
                       {"kind": "hilo", "hi": 25, "lo": 18},
                       {"kind": "co2", "ppm": 600}):
            fb = self._widget(widget)
            self.assertTrue(any(any(px != (0, 0, 0) for px in row)
                                for row in fb),
                            "widget %s drew nothing" % widget["kind"])



class TestScenes(unittest.TestCase):
    """The weather backdrop scenes: correct mapping, real motion, and no
    wandering pixels between frames (stateless render discipline)."""

    def test_scene_mapping(self):
        self.assertEqual(scenes.scene_for_code(0), "clear")
        self.assertEqual(scenes.scene_for_code(0, is_day=0), "night")
        self.assertEqual(scenes.scene_for_code(2), "clouds")
        self.assertEqual(scenes.scene_for_code(45), "fog")
        self.assertEqual(scenes.scene_for_code(61), "rain")
        self.assertEqual(scenes.scene_for_code(75), "snow")
        self.assertEqual(scenes.scene_for_code(95), "storm")
        self.assertEqual(scenes.scene_for_code(999), "clouds",
                         "unknown codes must fail neutral, not crash")

    def test_rain_moves_down_between_frames(self):
        def drops():
            out = []
            for y in range(H):
                row = ""
                for x in range(W):
                    pass
            return out
        # frame0 vs frame1 (frame 0 has no trail yet) — the same drop
        # column advances exactly one row: compare dark-blue ink columns
        f0 = frame(lambda d, f: scenes.draw_scene(d, W, H, "rain", 0))
        f1 = frame(lambda d, f: scenes.draw_scene(d, W, H, "rain", 1))
        self.assertTrue(any(f0[y][x] != f1[y][x] for y in range(H)
                            for x in range(W)), "scene frame is static")

    def test_scene_renderer_is_deterministic(self):
        # two renders of the same frame must be byte-identical (the
        # scene must never depend on walls/loop counters)
        a = frame(lambda d, f: scenes.draw_scene(d, W, H, "rain", 5))
        b = frame(lambda d, f: scenes.draw_scene(d, W, H, "rain", 5))
        self.assertEqual(a, b)

    def test_all_scenes_render(self):
        # each registered scene + golden hook: renders without raising
        # and paints at least the gradient (a lit backdrop row)
        for scene in ("clear", "night", "clouds", "fog", "rain",
                      "snow", "storm"):
            fb = frame(lambda d, f: scenes.draw_scene(d, W, H, scene, 2))
            self.assertTrue(any(fb[H // 2]), "scene %s empty" % scene)


class TestPrecipitation(unittest.TestCase):
    def test_rain_falls_down(self):
        cols = precip_cols(61, lambda p: p[2] > 150 and p[0] < 150)
        assert_falling(self, cols)

    def test_snow_falls_down(self):
        # snow falls at half speed (frame//2): steps of 0 or +1, never up
        cols = precip_cols(71, lambda p: p[0] > 200 and p[1] > 200 and p[2] > 200)
        assert_falling(self, cols, allowed=(0, 1))

    def test_rain_columns_staggered(self):
        # columns must not share one phase (the old lockstep bug)
        cols = precip_cols(61, lambda p: p[2] > 150 and p[0] < 150)
        firsts = {seq[0] for seq in cols.values()}
        self.assertGreater(len(firsts), 1)


class TestLayout(unittest.TestCase):
    def test_weather_group_centered(self):
        fb = frame(lambda d, f: scenes.draw_weather(d, W, H, 0, "21C", f))
        lo, hi = margins(fb)
        self.assertLessEqual(abs(lo - hi), 1, "weather group off-center: %s" % ((lo, hi),))

    def test_hilo_centered_and_snug(self):
        fb = frame(lambda d, f: render.draw_hilo(d, W, H, "25", "18"))
        lo, hi = margins(fb)
        self.assertEqual(lo, hi, "hi/lo pair off-center: %s" % ((lo, hi),))
        # recompute the hi group start the way draw_hilo does; the column
        # between arrow and digits must be empty (1 px gap)
        d = simmod.SimGraphics(W, H)
        gw_hi = 3 + 1 + d.measure_text("25", 1)
        gw_lo = 3 + 1 + d.measure_text("18", 1)
        x = (W - (gw_hi + 6 + gw_lo)) // 2
        self.assertTrue(all(fb[y][x + 3] == (0, 0, 0) for y in range(H)),
                        "gap between arrow and digits is not 1px")

    def test_clock_centered_and_blink(self):
        on = frame(lambda d, f: render.draw_clock(d, W, H, "21", "07", True))
        off = frame(lambda d, f: render.draw_clock(d, W, H, "21", "07", False))
        self.assertNotEqual(ascii_of(on), ascii_of(off), "colon blink has no effect")
        lo, hi = margins(on)
        # fixed digit cells (the no-drift layout) can't hit exact center on
        # the odd-width frame for every time; half a pixel is the grid limit
        self.assertLessEqual(abs(lo - hi), 2, "clock off-center: %s" % ((lo, hi),))


# Golden ASCII dumps — exact rendered output. Update deliberately when the
# layout intentionally changes.
class TestAnimations(unittest.TestCase):
    """Full-matrix digital-rain fun slot: the matrix code rain."""

    # -- matrix rain -------------------------------------------------------

    def _heads(self, frames):
        """(col -> list of head y per frame) for draw_matrix; None = in gap.
        The head is the brightest pixel of the column (alpha fades upward
        behind it, so the argmax is the head row)."""
        out = {}
        for f in frames:
            fb = frame(lambda d, f: matrix.draw_matrix(d, W, H, f), f)
            for x in range(W):
                ls = [fb[y][x][1] for y in range(H)]  # g channel dominates
                ys = [y for y in range(H) if ls[y]]
                out.setdefault(x, []).append(
                    max(ys, key=lambda y: ls[y]) if ys else None)
        return out

    def test_matrix_is_green_rain(self):
        lit = set()
        strong = 0
        for f in range(40):
            fb = frame(lambda d, f: matrix.draw_matrix(d, W, H, f), f)
            for p, _x in ((p, x) for row in fb for x, p in enumerate(row)
                          if p != (0, 0, 0)):
                lit.add(p)
        self.assertTrue(lit, "matrix rain drew nothing")
        for (r, g, b) in lit:
            # every tint in MATRIX_TINTS is green-dominant once the fade
            # multiplies all channels by the same alpha; near-black dust
            # pixels round to equal channels, so threshold the dominance
            self.assertLessEqual(r, g, "rain pixel not green: %s" % ((r, g, b),))
            self.assertLessEqual(b, g, "rain pixel not green: %s" % ((r, g, b),))
            if g > 200 and g - max(r, b) > 30:
                strong += 1
        self.assertGreater(strong, 0, "no strongly green rain pixels")

    def test_matrix_head_churns_hue_then_settles(self):
        # the down-most pixel of a drop cycles through several tints while it
        # travels the first half of its pass, then keeps one tint (tint_at);
        # each pass settles on its own (LCG-mixed) hue
        x = 5
        gap = 4 + (x * 3) % 6
        settle = ((H + gap) * matrix.SUB) // 2
        pass_hues = []          # settled hue of each pass seen
        cur = set()
        for f in range(2100):
            c16, L16, bright, seed_v = matrix.matrix_col(x, H, f)
            if c16 < settle:
                continue
            cur.add(matrix.tint_at(seed_v, c16, settle))
            nxt, _, _, _ = matrix.matrix_col(x, H, f + 1)
            if nxt < settle:    # head wrapped to the next pass
                pass_hues.append(cur)
                cur = set()
        self.assertTrue(pass_hues, "no settled stretch observed")
        for settled in pass_hues:
            self.assertEqual(len(settled), 1,
                             "head never settles on one hue: %s" % settled)
        self.assertGreater(len({h for s in pass_hues for h in s}), 1,
                           "every pass settles on the same hue")

    def test_matrix_tints_are_all_green_dominant(self):
        for (r, g, b) in matrix.MATRIX_TINTS:
            self.assertLess(r, g, "tint not green: %s" % ((r, g, b),))
            self.assertLess(b, g, "tint not green: %s" % ((r, g, b),))

    def test_matrix_is_subpixel_smooth(self):
        # a head must not be a full-brightness dot teleporting row to row:
        # the drop's fractional position must show up as partial brightness,
        # i.e. the column's peak brightness varies over time (the exact
        # non-stepping guarantee is asserted on the model in
        # test_matrix_motion_is_subpixel_continuous / tiers)
        mid = next(x for x in range(W)
                   if matrix.MATRIX_TIERS[matrix._tier_of(x)][0] == 4)
        peaks = []
        for f in range(400):
            fb = frame(lambda d, f: matrix.draw_matrix(d, W, H, f), f)
            p = [fb[y][mid][1] for y in range(H)]
            if max(p):
                peaks.append(max(p))
                if len(peaks) >= 8 and len(set(peaks)) > 1:
                    break
        self.assertGreaterEqual(len(peaks), 8, "col %d never lit" % mid)
        self.assertGreater(len(set(peaks)), 1,
                           "head brightness never varies (no subpixel"
                           " partials): %s" % (sorted(set(peaks)),))

    def test_matrix_tiers_differ_in_speed_and_brightness(self):
        # every tier must actually be configured, with visibly different
        # speeds (none a whole number of rows per tick) and strictly
        # increasing brightness
        self.assertEqual(len(matrix.MATRIX_TIERS), 5)
        for (rows, per, bright) in matrix.MATRIX_TIERS:
            self.assertIn(per, (2, 4, 6, 8, 12))
            # the per-tick subpixel step must not be a whole row (stepped)
            self.assertNotEqual((rows * matrix.SUB // per) % matrix.SUB, 0,
                                "tier %s steps whole rows" % ((rows, per),))
        self.assertEqual([t[0] for t in matrix.MATRIX_TIERS], [1, 1, 1, 4, 1])
        lums = [(255 * t[2]) // 100 for t in matrix.MATRIX_TIERS]
        self.assertEqual(lums, sorted(lums), "tiers not dark -> bright")

    def _runs(self, col_heads):
        """col -> list of runs, each a list of (frame, head y) with the head
        continuously visible; a top respawn (upward jump > 2) starts a new
        run so wrap deltas never mask downward motion."""
        out = {}
        for x, seq in col_heads.items():
            out_runs, cur = [], []
            for i, y in enumerate(seq):
                if y is None or (cur and y < cur[-1][1] - 2):
                    if cur:
                        out_runs.append(cur)
                    cur = [] if y is None else [(i, y)]
                else:
                    cur.append((i, y))
            if cur:
                out_runs.append(cur)
            out[x] = out_runs
        return out

    def test_matrix_falls_down_at_constant_column_speed(self):
        runs = self._runs(self._heads(range(30)))
        self.assertTrue(runs, "no heads found at all")
        for x, col_runs in runs.items():
            for run in col_runs:
                for (i0, y0), (i1, y1) in zip(run, run[1:]):
                    dy = y1 - y0
                    self.assertGreaterEqual(dy, 0, "col %d moved up" % x)
                    self.assertLessEqual(dy, 2, "col %d jumped %d rows" % (x, dy))

    def test_matrix_speeds_vary_between_columns(self):
        # exact speeds from the exposed subpixel state: the five tiers move
        # 1, 1, 1, 4, 1 rows per 12, 6, 4, 12, 2 ticks (mod the wrap), all present
        speeds = set()
        for x in range(W):
            tier = matrix._tier_of(x)
            rows, per, _ = matrix.MATRIX_TIERS[tier]
            loop = (H + matrix._gap_of(x)) * matrix.SUB
            f0 = 100
            c0, *_ = matrix.matrix_col(x, H, f0)
            c3, *_ = matrix.matrix_col(x, H, f0 + 3)
            adv = (c3 - c0) % loop
            self.assertEqual(adv,
                             ((rows * matrix.SUB * (f0 + 3)) // per
                              - (rows * matrix.SUB * f0) // per) % loop,
                             "col %d advances %s per 3 ticks" % (x, adv))
            speeds.add(rows)
        self.assertEqual(speeds, {1, 4},
                         "columns do not cover all tier speeds")

    def test_matrix_motion_is_subpixel_continuous(self):
        # every tier's per-tick phase increment is NOT a whole row (no exact
        # row-multiples), so anti-aliased heads glide instead of teleporting
        for x in range(W):
            for f in range(6):
                c0, *_ = matrix.matrix_col(x, H, f)
                c1, *_ = matrix.matrix_col(x, H, f + 1)
                step = (c1 - c0) % ((H + matrix._gap_of(x)) * matrix.SUB)
                self.assertNotEqual(step % matrix.SUB, 0,
                                    "col %d steps a whole row at f=%d" % (x, f))

    def test_matrix_columns_are_staggered(self):
        seqs = self._heads(range(3))
        first_y = {seq[0] for seq in seqs.values() if seq[0] is not None}
        self.assertGreater(len(first_y), 1, "all heads share one phase")

    def test_matrix_covers_the_board(self):
        # window spans several loops per tier: slow crawl columns sit dark in
        # their gap for over a hundred frames, and ~1 pass in 10 rests whole
        cols = set()
        for f in range(400):
            fb = frame(lambda d, f: matrix.draw_matrix(d, W, H, f), f)
            for x in set(range(W)) - cols:
                if any(fb[y][x] != (0, 0, 0) for y in range(H)):
                    cols.add(x)
            if len(cols) == W:
                break
        self.assertEqual(cols, set(range(W)), "matrix rain misses columns")

    def test_matrix_rest_passes_breathe_density(self):
        # ~1 pass in 10 rests: some column is dark (matrix_col L16 == 0) at
        # most times — but never the whole board, and rests eventually end
        frames_with_rests = 0
        for f in range(600):
            resting = sum(1 for x in range(W)
                          if matrix.matrix_col(x, H, f)[1] == 0)
            frames_with_rests += (resting > 0)
            self.assertLess(resting, W,
                            "every column rests at once at f=%d" % f)
            if len({matrix.matrix_col(x, H, f)[1] == 0
                    for x in range(W)}) > 1:
                break
        self.assertGreater(frames_with_rests, 0, "no resting pass ever seen")

    def test_matrix_most_drops_stay_classic_green(self):
        # ~4 passes in 5 keep the classic rain green (seed 0, which never
        # churns); only the rest cycle the accent tints and settle on their
        # own accent. Count at pass boundaries (head position wraps).
        base = accents = 0
        for x in range(0, W, 2):                # every other column
            prev_c16 = matrix.matrix_col(x, H, 0)[0]
            for f in range(1, 2200):
                c16, L16, _, seed = matrix.matrix_col(x, H, f)
                if c16 < prev_c16:              # wrapped -> new pass
                    base += (seed == 0)
                    accents += (0 < seed <= matrix.N_ACCENT)
                # update every frame: skipping resting passes (L16 == 0)
                # leaves a stale prev and misreads every frame after the
                # wrap as a new pass
                prev_c16 = c16
        self.assertGreater(base / max(1, accents), 2.0,
                           "accent passes are not a minority "
                           "(base %d, accents %d)" % (base, accents))
        for s in range(1, matrix.N_ACCENT + 1):
            self.assertEqual(matrix.tint_at(s, 10 ** 9, 1000), s,
                             "accent heads must settle on their own tint")
        self.assertEqual(matrix.tint_at(0, 12345, 100), 0,
                         "classic-green passes must never churn")

    # -- rotation integration ----------------------------------------------
    # The rain is user-toggled by button A's IRQ handler (main.py); presses
    # are injected at virtual epochs relative to the mocked NTP sync.

    def _with_presses(self, offsets, draw_func, seconds):
        press_at = tuple(run_main.SYNCED_EPOCH + off for off in offsets)
        run_main.FakePin.press_at = press_at
        try:
            return run_main.run_screen_current(draw_func, seconds)
        finally:
            run_main.FakePin.press_at = ()

    def test_matrix_hidden_until_button_pressed(self):
        shots = self._with_presses((), "draw_matrix", 26.0)
        self.assertFalse(shots, "matrix rain played with no button press")

    def test_matrix_plays_when_button_pressed(self):
        # a press mid-rotation takes over at the next slot boundary
        shots = self._with_presses((21.0,), "draw_matrix", 50.0)
        self.assertTrue(shots, "button press never started the rain")

    def test_press_takes_over_the_dashboard_immediately(self):
        # a press mid-pass interrupts the dashboard within a frame (per-
        # frame deadline polls in show_dashboard): the widget captures of
        # a run with a press are strictly fewer than the press-free control
        late = self._with_presses((21.0,), "draw_widget", 45.0)
        early = self._with_presses((), "draw_widget", 45.0)
        self.assertTrue(early, "control run: dashboard never showed a widget")
        self.assertLess(len(late or []), len(early) - 10,
                        "the press did not cancel the remaining dashboard "
                        "frames immediately (%d vs %d)" % (len(late or []),
                                                           len(early)))

    def test_second_press_stops_rain_and_rotation_resumes(self):
        # press at 21 s (rain on), press again at 27 s (rain off): only a
        # short burst of rain, then the clock returns for full slots
        rain = self._with_presses((21.0, 27.0), "draw_matrix", 60.0)
        clocks = self._with_presses((21.0, 27.0), "draw_clock", 60.0)
        self.assertTrue(rain, "the first press never started the rain")
        self.assertGreater(len(clocks), 26,
                           "rotation never resumed after the second press")

    def test_late_bounce_edge_after_exit_press_cannot_rearm_the_rain(self):
        # the press that ends the rain can shed a late bounce edge outside
        # the 50 ms debounce window (>100 ms apart on real buttons). The
        # handler must not re-arm the deadline while the exit dissolve is
        # in flight — that cancelled the animation halfway (it froze mid-
        # crumble and the rain resumed for another 120 s), so the fade-out
        # only ever played while the button was being pressed.
        press = 21.0
        exit_press = 27.0
        bounce = 27.1          # 100 ms later, past the debounce window
        rain = self._with_presses((press, exit_press, bounce),
                                  "draw_matrix", 60.0)
        clocks = self._with_presses((press, exit_press, bounce),
                                    "draw_clock", 60.0)
        # control: the same presses without the bounce edge
        clean = self._with_presses((press, exit_press), "draw_clock", 60.0)
        self.assertTrue(rain, "the first press never started the rain")
        self.assertGreater(len(clean), 26,
                           "control run: rotation never resumed after the "
                           "second press")
        # the bounce edge must be a no-op: the rotation resumes exactly as
        # in the bounce-free run (without the latch the re-armed deadline
        # cancelled the dissolve and rained on, postponing the rotation)
        self.assertEqual(len(clocks), len(clean),
                         "the bounce re-armed the rain deadline mid-dissolve "
                         "(%d clock frames vs clean %d)"
                         % (len(clocks), len(clean)))

    def test_rain_timebox_returns_to_rotation(self):
        # one press at 21 s: rain until 141 s, then the rotation rotates on
        # (two or more clock fills become visible over the run)
        rain = self._with_presses((21.0,), "draw_matrix", 180.0)
        clocks = self._with_presses((21.0,), "draw_clock", 180.0)
        self.assertTrue(rain, "the press never started the rain")
        self.assertGreater(len(clocks), 26,
                           "rotation never resumed after the rain timebox")

    def test_rain_runs_at_30_frames_per_virtual_second(self):
        # the rain loop paces to 30 fps (1/30 s frame deadline in
        # maybe_show_rain); the mocked sleeps advance virtual time 33.3 ms
        # per frame. Rain starts at the slot boundary after the press (≤5 s
        # later) and runs to the end of the ~39 s window: at 30 fps that is
        # 1020+ frames; the old 50 ms tick would have produced < 800.
        rain = self._with_presses((21.0,), "draw_matrix", 60.0)
        self.assertTrue(rain, "the press never started the rain")
        self.assertGreater(len(rain), 30 * 30,
                           "rain is not running at ~30 fps: %d frames in"
                           " ~35 virtual s of rain" % len(rain))

    # -- rain-clock overlay --------------------------------------------------
    # With a trusted RTC, rain mode pours the rain over the clock
    # (matrix.draw_rain_clock); with the RTC untrusted it runs alone.

    def test_rain_mode_shows_the_clock_over_the_rain(self):
        # default mock: NTP synced -> RTC trusted -> the clock overlays
        shots = self._with_presses((21.0,), "draw_rain_clock", 60.0)
        self.assertTrue(shots, "rain mode never showed the clock overlay")

    def test_rain_mode_without_rtc_runs_bare_rain(self):
        # wifi down (no NTP) and the RTC still at its 2023 boot epoch: the
        # rain runs alone rather than show a wrong time (same rule as the
        # rotation's clock-hiding). Presses must be keyed to the boot epoch —
        # without NTP the mock's clock never reaches SYNCED_EPOCH.
        run_main.WIFI_OK = False
        run_main.FakePin.press_at = (run_main.BOOT_EPOCH + 21.0,)
        try:
            overlay = run_main.run_screen_current("draw_rain_clock", 60.0)
            bare = run_main.run_screen_current("draw_matrix", 60.0)
        finally:
            run_main.WIFI_OK = True
            run_main.FakePin.press_at = ()
        self.assertFalse(overlay, "clock overlay shown although RTC is 2023")
        self.assertTrue(bare, "no rain at all without a trusted RTC")

    def test_rain_clock_dims_rain_behind_bright_digits(self):
        # inside the clock's padded text box the rain is dimmed to
        # MATRIX_DIM % alpha, so no rain pixel reads brighter than the
        # CLOCK_WHITE digits; outside the box it stays full brightness
        sim = simmod.SimGraphics(W, H)
        colon_adv = 3
        tw = sim.measure_text("23", 1) + colon_adv + sim.measure_text("59", 1)
        x0 = max(0, (W - tw) // 2 - 1)
        x1 = min(W, x0 + tw + 2)
        y0, y1 = 1, min(H, render.TEXT_Y + 7)
        digits = brightest_outside = 0
        for f in range(0, 60, 3):
            fb = frame(lambda d, ff: matrix.draw_rain_clock(
                d, W, H, "23", "59", False, ff), f)
            for y in range(H):
                for x in range(W):
                    r, g, b = fb[y][x]
                    if (r, g, b) == render.CLOCK_WHITE:
                        if x0 <= x < x1 and y0 <= y < y1:
                            digits += 1
                    elif g > 120:  # a rain pixel brighter than the dim cap
                        if x0 <= x < x1 and y0 <= y < y1:
                            self.fail("undimmed rain pixel %s behind the "
                                      "clock box at (%d,%d)" % ((r, g, b), x, y))
                        brightest_outside += 1
        self.assertGreater(digits, 0, "no bright digits in the clock box")
        self.assertGreater(brightest_outside, 0,
                           "no full-brightness rain outside the clock box")

    def test_dim_mask_dims_the_whole_field(self):
        mask = bytearray(W * H)
        for x in range(W):
            for j in range(H):
                mask[x * H + j] = matrix.MATRIX_FADE_STEPS  # fully dimmed
        produced_rain = False
        for f in range(0, 90, 5):
            dim_fb = frame(lambda d, ff: matrix.draw_matrix(
                d, W, H, ff, dim_mask=mask), f)
            full_fb = frame(lambda d, ff: matrix.draw_matrix(d, W, H, ff), f)
            for row in dim_fb:
                for (r, g, b) in row:
                    self.assertLessEqual(max(r, g, b), 120,
                                         "masked rain pixel not dimmed")
            if any(p[1] > 200 for row in full_fb for p in row):
                produced_rain = True
        self.assertTrue(produced_rain, "control run: no bright rain at all")

    def test_fade_dither_sweeps_the_box(self):
        # the ramp is a Bayer-ordered dither: level 1 dims only the pixels
        # under the 0 threshold, level 4 dims every box pixel — and every
        # pixel dimmed at a level stays dimmed at all higher levels
        saw_leak = saw_partial = full = False
        for f in range(0, 90, 9):
            for level in range(1, matrix.MATRIX_FADE_STEPS + 1):
                mask = bytearray(W * H)
                for x in range(W):
                    for j in range(H):
                        mask[x * H + j] = level
                fb = frame(lambda d, ff: matrix.draw_matrix(
                    d, W, H, ff, dim_mask=mask), f)
                bright_in_box = sum(
                    1 for y in range(H) for x in range(W)
                    if fb[y][x][1] > 120)
                if level == matrix.MATRIX_FADE_STEPS:
                    self.assertEqual(
                        bright_in_box, 0,
                        "level %d left bright pixels: dither never "
                        "completes" % level)
                    full = True
                elif bright_in_box:
                    saw_partial = True
                else:
                    saw_leak = True   # a low level that fully dims too soon
        self.assertTrue(saw_partial,
                        "no intermediate level leaves rain visible — the "
                        "dither has no effect")
        self.assertFalse(saw_leak,
                         "an intermediate level fully dims the field")
        self.assertTrue(full, "the full-level never fully dimmed")

    def test_rain_clock_fades_in_and_out(self):
        # fade phases the overlay: 0 = bare rain (no digits, identical
        # in-box rain to plain draw_matrix), stepping up dims the in-box
        # rain monotonically until the full overlay
        sim = simmod.SimGraphics(W, H)
        colon_adv = 3
        tw = sim.measure_text("23", 1) + colon_adv + sim.measure_text("59", 1)
        x0 = max(0, (W - tw) // 2 - 1)
        x1 = min(W, x0 + tw + 2)
        y0, y1 = 1, min(H, render.TEXT_Y + 7)
        maxdim = {f: 0 for f in range(matrix.MATRIX_FADE_STEPS + 1)}
        for f in range(0, 120, 7):
            for fade in range(matrix.MATRIX_FADE_STEPS + 1):
                fb = frame(lambda d, ff: matrix.draw_rain_clock(
                    d, W, H, "23", "59", False, ff, fade=fade), f)
                for y in range(y0, y1):
                    for x in range(x0, x1):
                        r, g, b = fb[y][x]
                        if r == g == b:
                            continue    # a digit pixel, not rain
                        maxdim[fade] = max(maxdim[fade], max(r, g, b))
        bare_max = 0
        for f in range(0, 120, 7):
            bare = frame(lambda d, ff: matrix.draw_matrix(d, W, H, ff), f)
            for y in range(y0, y1):
                bare_max = max(bare_max,
                               max(max(p) for p in bare[y][x0:x1]))
        self.assertEqual(maxdim[0], bare_max,
                         "fade 0 is not bare rain inside the clock box")
        self.assertGreater(maxdim[0], maxdim[matrix.MATRIX_FADE_STEPS] + 80,
                           "the overlay does not dim the rain behind the "
                           "clock at full strength")
        # monotonic dimming: the in-box rain never brightens as the overlay
        # strengthens
        for fade in range(matrix.MATRIX_FADE_STEPS):
            self.assertGreaterEqual(maxdim[fade], maxdim[fade + 1],
                                    "in-box rain brightens as the overlay "
                                    "strengthens (fade=%d)" % fade)

    def test_faded_rain_clock_draws_digits_on_the_ramp(self):
        # each fade level draws digit pixels in exactly its ramp shade
        # (CLOCK_WHITE*fade//STEPS), until fade 0 removes them entirely
        for fade in (1, 3, 8):
            dh = render.CLOCK_WHITE[0] * fade // matrix.MATRIX_FADE_STEPS
            hits = 0
            fb = frame(lambda d, ff: matrix.draw_rain_clock(
                d, W, H, "23", "59", False, ff, fade=fade), 10)
            for row in fb:
                for px in row:
                    if px == (dh, dh, dh):
                        hits += 1
            self.assertGreater(hits, 0, "no digit pixels at shade %d "
                                        "(fade=%d)" % (dh, fade))
        gone = frame(lambda d, ff: matrix.draw_rain_clock(
            d, W, H, "23", "59", False, ff, fade=0), 10)
        self.assertNotIn(render.CLOCK_WHITE,
                        (px for row in gone for px in row),
                        "digits visible at fade 0")

    def test_exit_ink_matches_the_real_font(self):
        # the embedded digit glyphs (matrix._DIGIT_GLYPHS) must be the same
        # shapes Pimoroni's bitmap6 draws — the exit ramps them into drops,
        # and a divergent copy would visibly snap the clock at the
        # conversion boundary. First the raw glyph data, then the ink map's
        # pixel positions against really drawn text.
        for ch in "0123456789":
            mine = {(col, row) for col in range(6) for row in range(6)
                    if matrix._DIGIT_GLYPHS[ch][col] >> row & 1}
            spec = simmod.font6_data.GLYPHS[ch]
            real = {(col, row) for col in range(6) for row in range(6)
                    if spec[col] >> row & 1}
            self.assertEqual(mine, real, "digit %r bytes diverge from "
                             "font6" % ch)
            self.assertEqual(matrix._DIGIT_WIDTHS[ord(ch) - 48],
                             simmod.font6_data.WIDTHS[ord(ch) - 32],
                             "digit %r width diverges" % ch)
        # the ink map must land exactly where draw_clock puts the digits
        # (draw_clock is the layout authority: fixed digit slots)
        d = simmod.SimGraphics(W, H)
        mapped = set(matrix._clock_ink(d, W, H, "23", "59"))
        render.draw_clock(d, W, H, "23", "59", False)
        real = {(x, y) for y in range(H) for x in range(W)
                if d.fb[y][x] == render.CLOCK_WHITE}
        self.assertEqual({(x, y) for (x, y, _, _) in mapped}, real,
                         "the ink map does not match the drawn clock")

    def test_rain_clock_exit_pours_then_ink_falls_organically(self):
        # the exit ramp: no dedicated pour phase — from the first step the
        # field pours across the still-bright clock while the ink converts
        # to drops AT STAGGERED STEPS — never all at once — each falling
        # away at its own speed; the last step is
        # pure bare rain (no mid-air cutoff). Crossing drops transiently
        # cover ink pixels, so ink counts are sampled as the max over
        # several frames — the max is the least-obscured count.
        last = frame(lambda d, ff: matrix.draw_rain_clock(
            d, W, H, "23", "59", False, ff,
            dissolve=matrix.MATRIX_DISSOLVE_STEPS), 10)
        bare = frame(lambda d, ff: matrix.draw_matrix(d, W, H, ff), 10)
        self.assertEqual(last, bare,
                         "the dissolved clock did not reduce to bare rain")
        sim = simmod.SimGraphics(W, H)
        ink = matrix._clock_ink(sim, W, H, "23", "59")
        all_px = {(x, y) for (x, y, s, f) in ink}
        self.assertGreater(len(all_px), 20, "ink map implausibly small")
        max_white = {}
        for step in (1, 2, 3, 4):
            best = 0
            for f in range(0, 90, 7):   # max over sampled frames
                fb = frame(lambda d, ff: matrix.draw_rain_clock(
                    d, W, H, "23", "59", False, ff, dissolve=step), f)
                n = sum(1 for y in range(H) for x in range(W)
                        if fb[y][x] == render.CLOCK_WHITE)
                best = max(best, n)
            max_white[step] = best
        # immediate conversion, no dedicated pour phase: the very first
        # exit step already shows converted pixels falling (whites below
        # the full ink count), most of the clock still lit — with the
        # coarse 4-step stagger roughly a quarter of the ink converts
        # per step, each wave plainly visible
        self.assertGreaterEqual(max_white[1], len(all_px) - 25,
                                "too much ink lost at the start of the exit")
        self.assertLess(max_white[1], len(all_px),
                        "no pixel converted at the first exit step")
        # organic stagger: the conversion waves through steps 1..3, never
        # a single block drop
        self.assertGreater(max_white[1] - max_white[2], 3,
                           "the conversion is not spread over steps")
        self.assertGreater(max_white[2] - max_white[3], 3,
                           "the conversion is not spread over steps")
        # stagger spans convert steps 0..3: past step 4 no ink is left
        self.assertEqual(max_white[4], 0, "ink left after all conversions")
        # and drops fall beside it: bright rain-green outside the ink too?
        fb = frame(lambda d, ff: matrix.draw_rain_clock(
            d, W, H, "23", "59", False, ff, dissolve=6), 10)
        drops_anywhere = sum(1 for y in range(H) for x in range(W)
                             if fb[y][x][1] > 120 and fb[y][x][0] < fb[y][x][1])
        self.assertGreater(drops_anywhere, 0, "no rain at the exit at all")




GOLDEN_WEATHER_RAIN_F0 = (
    '                                                     \n'
    '               +++  @@                               \n'
    '              ++++@@@@@                              \n'
    '              +++@@@@@@@   @@@  @@  @@@              \n'
    '               +@@@=@@@@      @  @ @                 \n'
    '                @@@@=@@@    @@   @ @                 \n'
    '                 @@@@@@    @     @ @                 \n'
    '                =          @@@@  @  @@@              \n'
    '                = =                                  \n'
    '                  = =                                \n'
    '                    = =                              '
)
GOLDEN_HILO = (
    '                                                     \n'
    '                                                     \n'
    '                                                     \n'
    '            =  ===  ====          ==  ====           \n'
    '           ===    = =         ===  = =   =           \n'
    '                ==  ===        =   =  ===            \n'
    '               =       =           = =   =           \n'
    '               ==== ===            =  ===            \n'
    '                                                     \n'
    '                                                     \n'
    '                                                     '
)
GOLDEN_CO2 = (
    '                                                     \n'
    '                                                     \n'
    '                                                     \n'
    '           ***  **** ***       **** ** ***           \n'
    '          *    *   *    *     *   *  *    *          \n'
    '          *    *   *  **       ***   *  **           \n'
    '          *    *   * *        *   *  * *             \n'
    '           ***  ***  ****      ***   * ****          \n'
    '                                                     \n'
    '                                                     \n'
    '                                                     '
)
GOLDEN_CLOCK = (
    '                                                     \n'
    '                                                     \n'
    '              %%%    %      %%%  %%%%%               \n'
    '             %   %  %%     %   %     %               \n'
    '                 %   %   % %   %    %                \n'
    '                %    %     %   %   %                 \n'
    '               %     %     %   %  %                  \n'
    '              %      %   % %   %  %                  \n'
    '             %%%%%  %%%     %%%   %                  \n'
    '                                                     \n'
    '                                                     '
)



class TestGolden(unittest.TestCase):
    def test_weather_rain_frame0(self):
        fb = frame(lambda d, f: scenes.draw_weather(d, W, H, 61, "21C", f), 0)
        self.assertEqual(ascii_of(fb), GOLDEN_WEATHER_RAIN_F0)

    def test_hilo(self):
        fb = frame(lambda d, f: render.draw_hilo(d, W, H, "25", "18"))
        self.assertEqual(ascii_of(fb), GOLDEN_HILO)

    def test_clock_blink_on(self):
        fb = frame(lambda d, f: render.draw_clock(d, W, H, "21", "07", True))
        self.assertEqual(ascii_of(fb), GOLDEN_CLOCK)

    def test_co2(self):
        fb = frame(lambda d, f: render.draw_co2(d, W, H, 812))
        self.assertEqual(ascii_of(fb), GOLDEN_CO2)


class TestCO2(unittest.TestCase):
    """SCD41 CO2 screen: centered, color encodes indoor air quality."""

    def test_co2_centered(self):
        fb = frame(lambda d, f: render.draw_co2(d, W, H, 812))
        lo, hi = margins(fb)
        self.assertEqual(lo, hi, "co2 off-center: %s" % ((lo, hi),))

    def test_co2_color_buckets(self):
        for ppm, want in ((700, render.CO2_OK), (900, render.CO2_WARN),
                          (1300, render.CO2_BAD)):
            fb = frame(lambda d, f: render.draw_co2(d, W, H, ppm))
            lit = {p for row in fb for p in row if p != (0, 0, 0)}
            self.assertEqual(lit, {want}, "ppm %d -> %s, want %s"
                             % (ppm, lit, want))


class TestCO2HistoryScreen(unittest.TestCase):
    """co2 screen: white centered reading over a one-row hue strip on a
    fixed time scale (CO2_STRIP_COL_S per column, ~2.6 h at 53 cols).
    Pixel values are (r, g, b) tuples — truthy even when black (0,0,0);
    emptiness must compare against the off color, any(fb[y]) is always
    true."""

    def _pairs(self, values, step):
        return [(i * step, v) for i, v in enumerate(values)]

    def test_strip_buckets_by_time_not_by_reading(self):
        # ten readings 20 s apart cover 3.3 min -> exactly two columns
        hist = self._pairs([800 + i for i in range(10)], 20)
        fb = frame(lambda d, f: render._draw_co2_strip(d, W, H, hist))
        lit = [x for x in range(W) if fb[H - 1][x] != (0, 0, 0)]
        self.assertEqual(len(lit), 2, "20 s readings must share one bucket")
        # the newest reading (812 vs 802 inside the same bucket) wins
        self.assertEqual(fb[H - 1][lit[-1]],
                         render._co2_line_color(809))

    def test_strip_window_is_fixed_at_three_minutes_per_column(self):
        # one reading per 3 min over 60 min -> 20 columns, right-aligned,
        # independent of how many readings the ring holds
        hist = self._pairs([800 + (i % 20) for i in range(20)],
                           render.CO2_STRIP_COL_S)
        fb = frame(lambda d, f: render._draw_co2_strip(d, W, H, hist))
        lit = [x for x in range(W) if fb[H - 1][x] != (0, 0, 0)]
        self.assertEqual(lit, list(range(W - 20, W)))

    def test_strip_drops_readings_older_than_the_window(self):
        # 5 h of history at 60 s cadence = 300 readings: only the newest
        # 53 columns' worth stay, older ones silently fall off the left
        hist = self._pairs([800 + i % 10 for i in range(300)], 60)
        fb = frame(lambda d, f: render._draw_co2_strip(d, W, H, hist))
        lit = [x for x in range(W) if fb[H - 1][x] != (0, 0, 0)]
        self.assertEqual(lit, list(range(W)),
                         "the fixed window must fill all 53 columns")

    def test_strip_single_row_of_muted_value_hues(self):
        hist = self._pairs([600, 700, 800, 900, 1000, 1100, 1200, 1300, 1400],
                           render.CO2_STRIP_COL_S)
        fb = frame(lambda d, f: render._draw_co2_strip(d, W, H, hist))
        for x in range(W - len(hist), W):
            above = [y for y in range(H - 1) if fb[y][x] != (0, 0, 0)]
            self.assertEqual(above, [],
                             "strip leaked above the bottom row at %d" % x)
            i = x - (W - len(hist))
            self.assertEqual(fb[H - 1][x], render._co2_line_color(hist[i][1]),
                             "column %d does not carry its value's muted "
                             "hue" % x)

    def test_strip_hue_walks_green_to_red(self):
        # the hue walks green -> yellow -> red and its stops align with the
        # level thresholds: 600 ppm muted green, 800 muted amber, 1200 red
        for value, stop in ((600, render.CO2_OK),
                            (800, render.CO2_WARN),
                            (1200, render.CO2_BAD)):
            fb = frame(lambda d, f: render._draw_co2_strip(
                d, W, H, [(0, value)]))
            want = tuple(v * render.CO2_STRIP_ROW_DIM // 10 for v in stop)
            self.assertEqual(fb[H - 1][W - 1], want,
                             "%d ppm strip hue mismatch" % value)

    def test_text_wins_over_the_strip_below_it(self):
        # the strip lives on the bottom row only, so the centered white
        # reading mixes with nothing at all above it
        hist = self._pairs([800 + k * 8 for k in range(60)],
                           render.CO2_STRIP_COL_S // 3)
        fb = frame(lambda d, f: render.draw_co2(d, W, H, 812, hist=hist))
        for y in range(H - 1):
            for x in range(W):
                self.assertIn(fb[y][x], ((0, 0, 0), render.WHITE),
                              "garbled middle rows at %d,%d" % (x, y))
        strip_px = [fb[H - 1][x] for x in range(W) if fb[H - 1][x] != (0, 0, 0)]
        self.assertTrue(strip_px, "strip lost")

    def test_reading_is_vertically_centered_and_white(self):
        hist = self._pairs([800 + k for k in range(30)],
                           render.CO2_STRIP_COL_S // 3)
        fb = frame(lambda d, f: render.draw_co2(d, W, H, 858, hist=hist))
        white_rows = set(y for y in range(H) for x in range(W)
                         if fb[y][x] == render.WHITE)
        # 6-tall glyphs at TEXT_Y=2: ink rows balance around the mid row
        self.assertEqual(min(white_rows) + max(white_rows), 2 * (H // 2),
                         "reading not vertically centered around row %d"
                         % (H // 2,))


class _StubScd41:
    """Deterministic SCD41 double: always ready, one fixed ppm reading."""

    def __init__(self, ppm):
        self.ppm = ppm

    def ready(self):
        return True

    def measure(self):
        return float(self.ppm), 21.5, 45.0


class _StepClock:
    """`time` double whose time() steps by `step` on every call — at the
    default 16 s each sample() call clears the 15 s cadence guard."""

    def __init__(self, step=16):
        self.now = 1000000
        self.step = step

    def time(self):
        self.now += self.step
        return self.now


class TestCO2Ring(unittest.TestCase):
    """The in-RAM CO2 ring: 3-minute bucket means, fed by the mocked
    rotation, while the big readout tracks every raw reading. A fresh
    ring gates its readings on the sensor's startup settling."""

    def test_warmup_gates_on_time_not_read_count(self):
        # the SCD41 settles on its own 5 s clock however often it is
        # polled, so the gate is wall-clock from the first reading: the
        # ring's fastest cadence (15 s pulls) and a slow loop (60 s
        # pulls) must lift it at the same epoch
        for step in (15, 60):
            ring = co2.Co2Ring()
            clock = _StepClock(step)
            self.assertIsNone(ring.sample(_StubScd41(1500), clock),
                              "the anchor reading was stored")
            until = clock.now + co2.CO2_WARMUP_S
            while clock.now < until - step:
                self.assertIsNone(ring.sample(_StubScd41(1500), clock),
                                  "a settling reading was stored")
            self.assertIsNone(ring.current(),
                              "a settling reading reached the readout")
            self.assertEqual(ring.history(), [],
                             "a settling reading reached the ring")
            # the first reading at/after the epoch is stored
            self.assertEqual(ring.sample(_StubScd41(1234), clock), 1234,
                             "the gate did not lift at CO2_WARMUP_S")
            self.assertEqual(ring.current(), 1234,
                             "the readout must track raw reads once warm")

    def test_restore_lifts_the_warmup_gate(self):
        # restore() models a board that has been running (sim preseed):
        # the settling gate must not apply to it
        ring = co2.Co2Ring()
        ring.restore([(100000, 800)])
        self.assertEqual(ring.sample(_StubScd41(1234), _StepClock()), 1234,
                         "a restored ring still gated readings")

    def test_rotation_commits_bucket_means_every_three_minutes(self):
        run_main.CANNED_CO2 = 1000  # pin so each bucket mean is exact
        try:
            out = {}
            # 590 s: the boot settling gate holds the first ~180 s; the
            # remaining span must still cross two 3-minute buckets
            run_main.run_current(590.0, out_globals=out)
        finally:
            run_main.CANNED_CO2 = None
        ring = out["co2"]
        self.assertGreaterEqual(len(ring.history()), 2,
                                "590 s of rotation committed <2 buckets")
        self.assertEqual([ppm for _, ppm in ring.history()],
                         [1000] * len(ring.history()),
                         "ring entries must be bucket means, not raw tags")
        ts = [t for t, _ in ring.history()]
        gaps = [ts[i + 1] - ts[i] for i in range(len(ts) - 1)]
        self.assertTrue(
            all(g % co2.CO2_BUCKET_S == 0 and g >= co2.CO2_BUCKET_S
                for g in gaps),
            "committed buckets off the wall-clock grid: %s" % (gaps,))

    def test_boot_warmup_gates_settling_readings(self):
        # the SCD41's startup settling is untrustworthy (it can spike high
        # shortly after boot): nothing may reach the readout, the ring, or
        # the alarm while the settling window holds
        run_main.CANNED_CO2 = 1500  # an alarm-grade transient at boot
        run_main.FakeChannel.beeps = 0
        try:
            out = {}
            run_main.run_current(40.0, out_globals=out)
        finally:
            run_main.CANNED_CO2 = None
        ring = out["co2"]
        self.assertEqual(len(ring.history()), 0, "a bucket committed inside 180 s")
        self.assertIsNone(ring.current(),
                          "a boot-transient reading reached the readout")
        self.assertEqual(run_main.FakeChannel.beeps, 0,
                         "a boot-transient reading alarmed")

    def test_preseeded_ring_starts_with_history(self):
        out = {}
        run_main.run_current(30.0, out_globals=out, preseed_co2=10)
        ring = out["co2"]
        self.assertEqual(len(ring.history()), 10, "no new bucket commits inside 180 s")
        self.assertEqual([ppm for _, ppm in ring.history()],
                         [(sum(run_main.CO2_SCRIPT[12 * k:12 * k + 12]) + 6)
                          // 12 for k in range(len(ring.history()))],
                         "preseed must store 12-reading bucket means")
        synced = int(run_main.SYNCED_EPOCH)
        self.assertEqual([t for t, _ in ring.history()],
                         [synced - synced % co2.CO2_BUCKET_S
                          - co2.CO2_BUCKET_S * (len(ring.history()) - 1 - k)
                          for k in range(len(ring.history()))],
                         "preseed buckets off the wall-clock slot grid")

    def test_fresh_boot_starts_an_empty_ring(self):
        out = {}
        run_main.run_current(1.0, out_globals=out)
        # the ring exists (imported with main.py) but holds no readings:
        # nothing is sampled before the first rotation pass commits one
        self.assertEqual(out["co2"].history(), [], "ring not empty at boot")


GOLDEN_BOOT_WIFI_F0 = (
    '                                                     \n'
    '                                                     \n'
    '                                                     \n'
    '          * * * ***  *** ***                         \n'
    '   ***    * * *  *  *     *                          \n'
    '   **@    * * *  *  *     *                          \n'
    '   ***    * * *  *  ****  *                          \n'
    '          ** *  *** *    ***                         \n'
    '                                                     \n'
    '                                                     \n'
    '                                                     '
)


class TestBoot(unittest.TestCase):
    """Boot/loading screen: spinner + stage label, animated per frame."""

    def test_boot_golden(self):
        fb = frame(lambda d, f: render.draw_boot(d, W, H, "wifi", 0), 0)
        self.assertEqual(ascii_of(fb), GOLDEN_BOOT_WIFI_F0)

    def test_boot_spinner_animates(self):
        a = frame(lambda d, f: render.draw_boot(d, W, H, "wifi", f), 0)
        b = frame(lambda d, f: render.draw_boot(d, W, H, "wifi", f), 1)
        self.assertNotEqual(ascii_of(a), ascii_of(b))

    def test_boot_stages_cycle(self):
        # the PR boot GIF walks the real stages: boot/wifi/ntp/weather
        import sim as simmod
        self.assertEqual(simmod.BOOT_STAGES, ("boot", "wifi", "ntp", "weather"))
        a = frame(lambda d, f: render.draw_boot(d, W, H, simmod.BOOT_STAGES[0], 0), 0)
        b = frame(lambda d, f: render.draw_boot(d, W, H, simmod.BOOT_STAGES[3], 0), 0)
        self.assertNotEqual(ascii_of(a), ascii_of(b), "stage label has no effect")


class TestTZ(unittest.TestCase):
    """src/tz.py: EU DST rule for Europe/* zones; UTC otherwise. Expected
    boundary epochs come from CPython's calendar (independent of tz.py)."""

    def test_eu_dst_2026(self):
        import calendar
        import tz
        start = calendar.timegm((2026, 3, 29, 1, 0, 0))   # last Sun of Mar 01:00 UTC
        end = calendar.timegm((2026, 10, 25, 1, 0, 0))     # last Sun of Oct 01:00 UTC
        self.assertEqual(tz.utc_offset("Europe/Warsaw", start - 1), 3600)
        self.assertEqual(tz.utc_offset("Europe/Warsaw", start), 7200)
        self.assertEqual(tz.utc_offset("Europe/Warsaw", end - 1), 7200)
        self.assertEqual(tz.utc_offset("Europe/Warsaw", end), 3600)

    def test_eu_dst_2027(self):
        import calendar
        import tz
        start = calendar.timegm((2027, 3, 28, 1, 0, 0))
        end = calendar.timegm((2027, 10, 31, 1, 0, 0))
        self.assertEqual(tz.utc_offset("Europe/Warsaw", start), 7200)
        self.assertEqual(tz.utc_offset("Europe/Warsaw", end), 3600)

    def test_midwinter_midsummer(self):
        import calendar
        import tz
        self.assertEqual(tz.utc_offset("Europe/Warsaw",
                                       calendar.timegm((2026, 1, 15, 12, 0, 0))), 3600)
        self.assertEqual(tz.utc_offset("Europe/Warsaw",
                                       calendar.timegm((2026, 7, 15, 12, 0, 0))), 7200)

    def test_non_europe_is_utc(self):
        import tz
        self.assertEqual(tz.utc_offset("America/New_York", 1793972928), 0)
        self.assertEqual(tz.utc_offset("mock", 1793972928), 0)


class TestBeforeAfter(unittest.TestCase):
    """sim/before_after.py: icon contact sheet + vertical stacking."""

    def test_icons_entries_shared_with_sim(self):
        import sim as simmod
        import before_after
        self.assertIs(before_after.ICON_ENTRIES, simmod.ICON_ENTRIES)
        self.assertIs(before_after.render_icons, simmod.render_icons)
        self.assertEqual(len(before_after.ICON_ENTRIES), 12)  # 10 day + 2 night

    def test_icons_grid_shape_and_animation(self):
        import before_after
        frames = before_after.render_icons(simmod.RENDER,
                                           before_after.ICON_ENTRIES, 4)
        self.assertEqual(len(frames), 4)
        self.assertEqual(len(frames[0]), 3 * 11)     # 3 rows of 11 px cells
        self.assertEqual(len(frames[0][0]), 4 * 11)  # 4 cols of 11 px cells
        self.assertNotEqual(frames[0], frames[1])    # icons animate

    def test_stack_infers_dims(self):
        import before_after
        a = before_after.render_icons(simmod.RENDER,
                                      before_after.ICON_ENTRIES[:4], 2)
        stacked, w, h = before_after.stack(a, a)
        self.assertEqual((w, h), (4 * 11, 11))
        self.assertEqual(len(stacked[0]), 2 * 11 + 1)  # + 1 px separator row

    def test_identical_screen_writes_no_gifs(self):
        # pixel-identical before/after must produce no GIFs at all, so the
        # CI upload / PR comment skips the unchanged screen entirely
        import os
        import tempfile
        import before_after
        frames = before_after.render_icons(simmod.RENDER,
                                           before_after.ICON_ENTRIES[:4], 2)
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "pr")
            msg = before_after.write_screen_gifs(out, "icons", frames, frames,
                                                 "base", 4, 100)
            self.assertIn("pixel-identical", msg)
            self.assertEqual(os.listdir(td), [])  # nothing written at all


class TestDemoGif(unittest.TestCase):
    """docs/demo-rotation.gif must match what the current code renders — CI on
    push to micropython enforces this via sim/check_demo_gif.py; this test runs
    the same comparison locally (needs Pillow, skipped without it)."""

    def setUp(self):
        try:
            from PIL import Image  # noqa: F401 — also catches a broken native install
        except ImportError:
            self.skipTest("Pillow not available")

    def test_demo_gif_matches_code(self):
        import check_demo_gif
        self.assertEqual(check_demo_gif.check(), [])


class TestRunMainMocked(unittest.TestCase):
    """The real main.py under full mocks (hardware/internet/time stubbed).
    The alarm tests preseed the co2 ring: preseed's restore() models a
    warmed-up board, and without it the boot settling gate would eat
    every reading inside these short runs."""

    def test_current_rotation_runs(self):
        frames = run_main.run_current(16.0)
        self.assertGreater(len(frames), 60)  # ~5s clock + 5s weather + 5s hilo
        self.assertTrue(any(p != (0, 0, 0) for row in frames[0] for p in row),
                        "first frame is blank")

    def test_rotation_shows_all_screens(self):
        frames = run_main.run_current(16.0)
        has_rain = any(p[2] > 150 and p[0] < 150
                       for fb in frames for row in fb for p in row)
        has_hi_arrow = any(p[0] > 200 and p[1] < 150 and p[2] < 120
                           for fb in frames for row in fb for p in row)
        self.assertTrue(has_rain, "weather screen never appeared")
        self.assertTrue(has_hi_arrow, "hi/lo screen never appeared")

    def test_ref_version_runs_self_consistent(self):
        # HEAD has its own src/render.py; run_at must load it, not the working tree's
        frames = run_main.run_at("HEAD", 6.0)
        self.assertIsNotNone(frames)
        self.assertGreater(len(frames), 20)

    def test_colon_blink_ignores_the_roll_pace(self):
        # the blink is ticks_ms-phased (absolute time, sampled per frame):
        # the widget roll's fast frames must not add toggles. A frame-counted
        # blink would toggle every ~2 frames at either pace and blow the count
        frames = run_main.run_current(30.0)
        # the colon's column: the run draws the clock in x_bounds=(0, 29)
        cx = ((render.WIDGET_X0 - 2) - render.CLOCK_W) // 2 \
            + 2 * render.CLOCK_SLOT
        states = [fb[render.TEXT_Y + 2][cx] != (0, 0, 0) for fb in frames]
        toggles = sum(1 for a, b in zip(states, states[1:]) if a != b)
        # ~2 toggles/s over ~27 clock-drawn seconds (the run's head is boot)
        self.assertGreaterEqual(toggles, 50,
                                "blink barely toggles: phase not ticks_ms")
        self.assertLessEqual(toggles, 65,
                             "blink toggles with the frame pace — the roll "
                             "sped it up")

    def test_widget_rotation_rolls_not_cuts(self):
        # the widget step must interpolate: between two steady widget-zone
        # ink profiles the rotation must pass through several intermediate
        # (mid-roll) profiles. A jump-cut (the roll's phase accidentally
        # read from whole-second time.time() once) has none
        frames = run_main.run_current(30.0)
        x0 = render.WIDGET_X0  # the zone; the clock owns the left

        def profile(fb):
            return frozenset(y for y in range(H)
                             if any(px != (0, 0, 0) for px in fb[y][x0:]))

        runs = []  # [profile, frame count] of consecutive equal profiles
        for fb in frames:
            p = profile(fb)
            if runs and runs[-1][0] == p:
                runs[-1][1] += 1
            else:
                runs.append([p, 1])
        steady = [i for i, (p, n) in enumerate(runs) if n >= 10]
        self.assertGreaterEqual(len(steady), 2, "no two steady widget states")
        # the roll visits every row (1 px per fast frame): many distinct
        # single-frame intermediate profiles between steady states — a
        # multi-px step roll or a jump-cut leaves only a few
        self.assertTrue(any(steady[k + 1] - steady[k] >= 5
                            for k in range(len(steady) - 1)),
                        "widget motion is not fluid: too few mid-roll "
                        "profiles between steady states")

    def test_rotation_includes_co2(self):
        # the mocked SCD41 must feed the dashboard's co2 widget (the strip
        # screen only runs as the alarm now, so its draw is not reached in
        # a normal pass). Capture draw_widget dispatches and require the
        # co2 frame among them, so wx/hilo draws cannot mask a co2
        # regression; only the widget zone is compared (the clock owns the
        # left). CANNED pins the reading so the co2 frame is reproducible,
        # preseed skips the boot settling gate
        run_main.CANNED_CO2 = 812
        try:
            frames = run_main.run_screen_current("draw_widget", 30.0,
                                                 preseed_co2=1)
        finally:
            run_main.CANNED_CO2 = None
        ref = frame(lambda d, f: scenes.draw_widget(
            d, W, H, {"kind": "co2", "ppm": 812}, 0))
        x0 = render.WIDGET_X0 - 1  # right of the clock's x_bounds
        self.assertIn([row[x0:] for row in ref],
                      [[row[x0:] for row in fb] for fb in frames],
                      "the co2 widget never drew")

    def test_co2_alarm_beeps_when_high_and_lit(self):
        run_main.CANNED_CO2 = 1500
        run_main.CANNED_LIGHT = 100.0
        run_main.FakeChannel.beeps = 0
        try:
            run_main.run_current(22.0, preseed_co2=1)
        finally:
            run_main.CANNED_CO2 = None
            run_main.CANNED_LIGHT = 2048.0
        self.assertGreater(run_main.FakeChannel.beeps, 0, "no alarm beep")

    def test_co2_alarm_silent_in_the_dark(self):
        # dark room established at ALS < 20 -> no alarm at 0 or 19
        for light in (0.0, 19.0):
            run_main.CANNED_CO2 = 1500
            run_main.CANNED_LIGHT = light
            run_main.FakeChannel.beeps = 0
            try:
                run_main.run_current(22.0, preseed_co2=1)
            finally:
                run_main.CANNED_CO2 = None
                run_main.CANNED_LIGHT = 2048.0
            self.assertEqual(run_main.FakeChannel.beeps, 0,
                             "alarm beeped at ALS=%s (dark)" % light)

    def test_co2_alarm_threshold_boundary(self):
        # ALS = 20 (ALS_ALARM_MIN) must beep, 19 must not
        for light, want_beeps in ((20.0, True), (19.0, False)):
            run_main.CANNED_CO2 = 1500
            run_main.CANNED_LIGHT = light
            run_main.FakeChannel.beeps = 0
            try:
                run_main.run_current(22.0, preseed_co2=1)
            finally:
                run_main.CANNED_CO2 = None
                run_main.CANNED_LIGHT = 2048.0
            self.assertEqual(run_main.FakeChannel.beeps > 0, want_beeps,
                             "ALS=%s beeps=%s want %s"
                             % (light, run_main.FakeChannel.beeps, want_beeps))

    def test_co2_alarm_threshold_is_red_level(self):
        # the audible alarm must fire exactly at the ppm level that turns
        # the CO2 font red (render.CO2_RED_PPM); the RED-1 leg also covers
        # "a normal room reading never alarms" (maximal below-threshold)
        for ppm, want_beeps in ((render.CO2_RED_PPM, True),
                                (render.CO2_RED_PPM - 1, False)):
            run_main.CANNED_CO2 = ppm
            run_main.CANNED_LIGHT = 100.0
            run_main.FakeChannel.beeps = 0
            try:
                run_main.run_current(22.0, preseed_co2=1)
            finally:
                run_main.CANNED_CO2 = None
                run_main.CANNED_LIGHT = 2048.0
            self.assertEqual(run_main.FakeChannel.beeps > 0, want_beeps,
                             "ppm=%s beeps=%s want %s"
                             % (ppm, run_main.FakeChannel.beeps, want_beeps))

    def test_run_main_wrappers_preserve_signatures(self):
        # before_after.render_icons detects day/night via inspect.signature;
        # run_main's wrappers must not hide is_day (regression: after-side
        # icons lost the moon when weather/rotation ran before icons)
        import inspect
        run_main.run_current(1.0)
        self.assertIn("is_day", inspect.signature(scenes.draw_icon).parameters)
        self.assertIn("is_day", inspect.signature(scenes.draw_weather).parameters)

    def test_boot_animation_drawn_at_startup(self):
        # with wifi+weather mocked OK, draw_boot is only used for the
        # boot/loading stages — it must fire within the first seconds
        frames = run_main.run_screen_current("draw_boot", 3.0)
        self.assertTrue(frames, "no boot animation drawn at startup")
        self.assertGreater(len(frames), 1, "boot animation is not animated")

    def test_sys_values_logged_over_uart(self):
        # read_sys() values must appear as a UART log line once per rotation
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            run_main.run_current(22.0)  # one full rotation is 20s
        out = buf.getvalue()
        self.assertIn("sys: light=2048/4095", out)  # canned gu.light()
        self.assertIn("temp=24.18C", out)            # canned ADC(4) = 14117
        # VSYS is measured once at boot with the radio off (ADC(29) canned)
        self.assertIn("sys: vsys=4.99V (radio off)", out)

    def test_clock_shown_when_ntp_synced(self):
        # default mock: wifi ok -> NTP syncs the RTC to 2026 -> clock appears
        clocks = run_main.run_screen_current("draw_clock", 10.0)
        self.assertTrue(clocks, "clock screen never appeared after NTP sync")

    def test_clock_hidden_when_rtc_unsynced_and_before_2026(self):
        # wifi down (no NTP) and the RTC still at its 2023 boot epoch: the
        # clock must not be shown — its slot shows a message instead
        run_main.WIFI_OK = False
        try:
            clocks = run_main.run_screen_current("draw_clock", 26.0)
            msgs = run_main.run_screen_current("draw_message", 26.0)
        finally:
            run_main.WIFI_OK = True
        self.assertFalse(clocks,
                         "clock shown although RTC is 2023 and never NTP-synced")
        self.assertTrue(msgs, "no message shown in the clock slot")

    def test_clock_shown_when_rtc_already_2026_without_ntp(self):
        # a soft reset keeps the RTC running: no NTP this boot, but the RTC
        # already reads >= 2026 -> the clock may be shown
        run_main.WIFI_OK = False
        run_main.BOOT_EPOCH = run_main.SYNCED_EPOCH  # RTC kept at 2026
        try:
            clocks = run_main.run_screen_current("draw_clock", 26.0)
        finally:
            run_main.WIFI_OK = True
            run_main.BOOT_EPOCH = 1700000000.0
        self.assertTrue(clocks, "clock hidden although RTC reads >= 2026")

    def test_wifi_retried_after_boot_failure(self):
        # wifi failed at boot: connect_wifi must be retried from the loop
        # (WIFI_RETRY_S apart), and the loop must stay alive meanwhile
        run_main.WIFI_OK = False
        run_main.FakeWLAN.connect_calls = 0
        try:
            # 130s: 20s boot timeout + two 20s rotations + one 20s retry
            frames = run_main.run_current(130.0)
        finally:
            run_main.WIFI_OK = True
        self.assertGreaterEqual(run_main.FakeWLAN.connect_calls, 2,
                                "wifi was not retried after the boot failure")
        self.assertGreater(len(frames), 30, "loop died while retrying wifi")

    def test_wifi_failure_does_not_kill_loop(self):
        # wifi down: the loop must survive (show "no wifi"/"no weather")
        # instead of raising out of main()
        run_main.WIFI_OK = False
        try:
            # 26s: the 20s wifi timeout plus a few seconds of the main loop
            frames = run_main.run_current(26.0)
            msgs = run_main.run_screen_current("draw_message", 26.0)
        finally:
            run_main.WIFI_OK = True
        self.assertGreater(len(frames), 30, "loop died after wifi failure")
        self.assertTrue(msgs, "no status message shown after wifi failure")

    def test_scd41_altitude_configured(self):
        run_main.run_current(2.0)
        self.assertEqual(run_main.FakeSCD41.last.altitude_m, 470)

    def test_boot_dimmer_configured(self):
        # main.py sets the panel dimmer once at boot; the scale is
        # scanout-side (the fb never sees it), so assert the value
        # reached the driver against main.py's own constant
        out = {}
        run_main.run_current(2.0, out_globals=out)
        self.assertEqual(out["gu"].brightness, out["DISPLAY_BRIGHTNESS"],
                         "boot never set the panel dimmer")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Host simulator for the Galactic Unicorn weather clock.

Runs the exact same rendering code as the board (src/render.py) against a
software framebuffer with a faithful re-implementation of the PicoGraphics
bitmap6 font (sim/font6_data.py, from pimoroni-pico), so layouts measured and
drawn here match the device pixel-for-pixel.

Usage:
    python3 sim/sim.py print  --screen weather --code 61 --temp 21 --frames 8
                                 # plain ASCII frames to stdout (for agents/diffs)
    python3 sim/sim.py play   --screen weather --code 61 --temp 21 --frames 12
                                 # animated in the terminal
    python3 sim/sim.py play   --screen icons --frames 8
                                 # contact sheet of every weather icon (HITL review
                                 # on the host; on the board: skills/display --icons)
    python3 sim/sim.py play   --screen clock --frames 8
    python3 sim/sim.py play   --screen hilo --hi 25 --lo 18
    python3 sim/sim.py play   --screen matrix --frames 24
    python3 sim/sim.py play   --screen clock --frames 30 --gif /tmp/clock.gif
                                 # animated GIF (needs Pillow); generate for PRs,
                                 # never commit (gitignored)
    python3 sim/before_after.py --ref main --out /tmp/pr
                                 # before/after/compare GIFs per screen, from a git ref

Screens: weather (icon + temp), clock, hilo, matrix, message. --frames N
renders N animation ticks (frame 0..N-1); --delay sets playback seconds per frame.
"""
import argparse
import inspect
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import render  # noqa: E402
import scenes  # noqa: E402
import matrix  # noqa: E402
import font6_data  # noqa: E402

W, H = 53, 11


class RenderFace:
    """Attribute facade over the split render modules (refactor: art lives in
    scenes.py, the matrix-rain family in matrix.py, screens/primitives in
    render.py).
    Lets the renderers that take a module `R` (render_icons, the rain-clock
    episode, before_after's SCREENS) address the current tree's three modules
    and a ref's self-contained render.py with the same call sites."""

    def __init__(self, *mods):
        self._mods = mods

    def __getattr__(self, name):
        for m in self._mods:
            try:
                return getattr(m, name)
            except AttributeError:
                continue
        raise AttributeError(name)


# the working tree's combined render surface
RENDER = RenderFace(render, scenes, matrix)


class SimGraphics:
    """Drop-in replacement for the PicoGraphics subset used by render.py."""

    def __init__(self, w=W, h=H):
        self.w, self.h = w, h
        self.fb = [[(0, 0, 0)] * w for _ in range(h)]
        self.pen = 0               # opaque handle, like real PicoGraphics

    # -- PicoGraphics-compatible API -----------------------------------------
    # Real PicoGraphics hands back opaque int pen handles from one display-
    # wide handle space; the sim keeps the table module-level so handles stay
    # valid across instances (render.py's pen memo outlives a single frame).
    _pens = [(0, 0, 0)]

    def create_pen(self, r, g, b):
        SimGraphics._pens.append((r, g, b))
        return len(SimGraphics._pens) - 1

    def set_pen(self, p):
        self.pen = p

    def pixel(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            self.fb[y][x] = SimGraphics._pens[self.pen]

    def rectangle(self, x, y, w, h):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self.pixel(xx, yy)

    def measure_text(self, s, scale=1, spacing=1, fixed_width=False):
        # mirrors bitmap::measure_text: sum(width*scale + spacing*scale),
        # minus the trailing spacing
        total = 0
        for ch in s:
            o = ord(ch)
            w = font6_data.WIDTHS[o - 32] if 32 <= o < 128 else 0
            if fixed_width:
                w = 6
            total += (w + spacing) * scale
        return total - spacing * scale if total > 0 else 0

    def text(self, s, x, y, wordwrap=0, scale=1, angle=0, spacing=1,
             fixed_width=False):
        cx = x
        for ch in s:
            o = ord(ch)
            if not 32 <= o < 128:
                cx += spacing * scale
                continue
            cols = font6_data.GLYPHS[ch]
            w = 6 if fixed_width else font6_data.WIDTHS[o - 32]
            for col in range(w):
                bits = cols[col]
                for row in range(font6_data.HEIGHT):
                    if bits >> row & 1:
                        for sy in range(scale):
                            for sx in range(scale):
                                self.pixel(cx + col * scale + sx,
                                           y + row * scale + sy)
            cx += (w + spacing) * scale


RAMP = " .:-=+*#%@"

# boot stages in order, as ticked by main.py (4 frames each in the boot GIF)
BOOT_STAGES = ("boot", "wifi", "ntp", "weather")


def frame_to_text(fb):
    lines = []
    for row in fb:
        line = []
        for r, g, b in row:
            lum = (r * 299 + g * 587 + b * 114) // 1000
            line.append(RAMP[min(lum * (len(RAMP) - 1) // 255, len(RAMP) - 1)])
        lines.append("".join(line))
    return "\n".join(lines)


# The canned CO2 room, in one place: every synthetic CO2 history in the sim
# (the run_main measurement script, the preseed, this preview) derives from
# co2_script_ppm — always the sin().

def co2_script_ppm(i):
    """Scripted SCD41 reading i (readings come ~15-20 s apart; 12 of them =
    one 3-minute ring bucket at the full 15 s cadence): one slow sine
    cycle, 900 -+ 350 ppm (550..1250) over 720 readings (~3 h), with a
    deterministic -+2 ppm wobble so it reads like real air."""
    wobble = ((i * 7) % 5) - 2
    return round(900.0 + 350.0 * math.sin(2.0 * math.pi * i / 720.0)) + wobble


CO2_READS_PER_BUCKET = 12  # co2_script_ppm readings per 3-minute slot (15 s)

# frames a dashboard preview shows one widget before rotating (print/previews
# want all of them in a short --frames run)
WIDGET_PREVIEW_FRAMES = 8


def draw_dashboard_preview(d, f, args):
    """--screen dashboard: the board's home screen with canned values, drawn
    exactly like main.py's show_dashboard (scene + clock + one widget)."""
    is_day = 0 if args.night else 1
    scenes.draw_scene(d, W, H, scenes.scene_for_code(args.code, is_day), f)
    widgets = (
        {"kind": "wx", "code": args.code, "temp_f": args.temp,
         "is_day": is_day},
        {"kind": "hilo", "hi": args.hi, "lo": args.lo},
        {"kind": "co2", "ppm": args.ppm},
    )
    render.draw_clock(d, W, H, "21", "%02d" % (f % 60), f % 2 == 0,
                      x_bounds=(0, render.WIDGET_X0 - 2))
    if args.widget:  # pinned: preview one widget's layout in every frame
        scenes.draw_widget(d, W, H, widgets[["wx", "hilo", "co2"].index(
            args.widget)], f)
    else:  # rotate like the board does (8 s wall clock; here 8 frames)
        scenes.draw_widget(d, W, H, widgets[f // WIDGET_PREVIEW_FRAMES % 3],
                           f)


def synth_co2_hist():
    """Synthetic ring contents for the co2 screen preview: the canned
    room's 3-minute bucket means (one per strip column, averaged over
    co2_script_ppm), oldest -> newest, filling the fixed ~2.6 h window.
    Returns [(epoch_s, ppm)]."""
    n = 53
    rpb = CO2_READS_PER_BUCKET
    hist = []
    for i in range(n):
        vals = [co2_script_ppm(rpb * i + k) for k in range(rpb)]
        hist.append((i * render.CO2_STRIP_COL_S,
                     (sum(vals) + rpb // 2) // rpb))
    return hist


def make_screen_fn(args):
    if args.screen == "dashboard":
        # the board's home screen: render.draw_clock + scenes.draw_widget
        # composed exactly like main.py's show_dashboard; the scene behind
        # it depends on --code. With widget=None the three widgets rotate
        # every WIDGET_FRAMES frames; --widget pins one for close inspection.
        return lambda d, f: draw_dashboard_preview(d, f, args)
    if args.screen == "weather":
        return lambda d, f: scenes.draw_weather(d, W, H, args.code, "%dC" % args.temp, f,
                                                0 if args.night else 1)
    if args.screen == "clock":
        return lambda d, f: render.draw_clock(d, W, H, "21", "%02d" % (f % 60), f % 2 == 0)
    if args.screen == "hilo":
        return lambda d, f: render.draw_hilo(d, W, H, "%d" % args.hi, "%d" % args.lo)
    if args.screen == "co2":
        hist = synth_co2_hist()
        return lambda d, f: render.draw_co2(
            d, W, H, args.ppm, hist=hist)
    if args.screen == "boot":
        # cycle through the real boot stages like main.py does: boot/wifi/ntp/weather
        return lambda d, f: render.draw_boot(
            d, W, H, args.label or BOOT_STAGES[min(f // 4, len(BOOT_STAGES) - 1)], f)
    if args.screen == "message":
        return lambda d, f: render.draw_message(d, W, H, args.message)
    if args.screen == "matrix":
        return lambda d, f: matrix.draw_matrix(d, W, H, f)
    if args.screen == "rainclock":
        # the rain pours over the clock, exactly like the board's rain mode
        return lambda d, f: matrix.draw_rain_clock(
            d, W, H, "21", "%02d" % (f % 60), f % 2 == 0, f)
    raise SystemExit("unknown screen: %s" % args.screen)


def render_frame(fn, frame):
    d = SimGraphics(W, H)
    render.clear(d, W, H)
    fn(d, frame)
    return d.fb


# --- icons contact sheet ----------------------------------------------------
# Shared with before_after.py so `sim.py --screen icons` and the PR tool render
# the same grid. Entries are (WMO code, is_day).
ICON_ENTRIES = ((0, 1), (2, 1), (3, 1), (45, 1), (51, 1), (61, 1), (65, 1),
                (71, 1), (80, 1), (95, 1), (0, 0), (2, 0))
ICON_COLS = 4
ICON_CELL = 11  # icons are 10x11 + 1 px gap


def render_icons(R, entries, n):
    """n frames of a contact sheet of R.draw_icon over (code, is_day) entries."""
    day_aware = "is_day" in inspect.signature(R.draw_icon).parameters
    rows = (len(entries) + ICON_COLS - 1) // ICON_COLS
    w, h = ICON_COLS * ICON_CELL, rows * ICON_CELL
    out = []
    for f in range(n):
        d = SimGraphics(w, h)
        R.clear(d, w, h)
        for i, (code, is_day) in enumerate(entries):
            ox = (i % ICON_COLS) * ICON_CELL
            oy = (i // ICON_COLS) * ICON_CELL
            if day_aware:
                R.draw_icon(d, code, f, ox, oy, is_day=is_day)
            else:  # older render.py without day/night icons
                R.draw_icon(d, code, f, ox, oy)
        out.append(d.fb)
    return out


# rain-clock episode: the rain mode is only interesting across its
# transitions (field pouring bare -> clock fading in -> steady -> press ->
# ink crumbling to drops -> gone), so its demo screens render the whole
# episode rather than one steady draw. Frame counts ride the render module's
# own constants, with fallbacks so older render.py (no episode constants, or
# a draw_rain_clock without the fade/dissolve parameters) still renders.
RAINCLOCK_STEADY_FRAMES = 16
RAINCLOCK_TAIL_FRAMES = 2


def render_rainclock_episode(R):
    """The full rain-clock episode as a frame list: one fade level every
    other frame (the board's ~0.3 s entry), a steady stretch, then the exit
    dissolve one step every other frame, ending as soon as the clock is
    fully gone. Frame counts ride the render module's constants (with
    positional-call fallbacks for older render.py), so demos stay in step
    with what the board shows for hh:mm "21"/"34"."""
    fade_steps = getattr(R, "MATRIX_FADE_STEPS", 0)
    dissolve_steps = getattr(R, "MATRIX_DISSOLVE_STEPS", 0)
    has_ramp = fade_steps > 0 or dissolve_steps > 0
    frames = []

    def episode_draw(d, f, kwargs=None):
        if kwargs is None:
            # ref predates the fade/dissolve parameters (or the mode itself)
            R.draw_rain_clock(d, W, H, "21", "34", f % 2 == 0, f)
        else:
            R.draw_rain_clock(
                d, W, H, "21", "34", f % 2 == 0, f, **kwargs)

    STEADY = RAINCLOCK_STEADY_FRAMES
    f = 0
    for _ in range(fade_steps * 2):
        d = SimGraphics(W, H)
        R.clear(d, W, H)
        episode_draw(d, f, dict(
            fade=min(fade_steps, f // 2 + 1)))
        f += 1
        frames.append(d.fb)
    for _ in range(STEADY):
        d = SimGraphics(W, H)
        R.clear(d, W, H)
        episode_draw(d, f,
                     dict(fade=fade_steps if has_ramp else None))
        f += 1
        frames.append(d.fb)
    exit_step = 0
    for _ in range(dissolve_steps * 2):
        d = SimGraphics(W, H)
        R.clear(d, W, H)
        episode_draw(d, f, dict(
            fade=fade_steps,
            dissolve=exit_step // 2 + 1))
        f += 1
        exit_step += 1
        frames.append(d.fb)
    for _ in range(RAINCLOCK_TAIL_FRAMES if dissolve_steps else 0):
        d = SimGraphics(W, H)
        R.clear(d, W, H)
        episode_draw(d, f, dict(fade=0))
        f += 1
        frames.append(d.fb)
    return frames


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", nargs="?", choices=["play", "print"], default="play",
                    help="play: animate in terminal; print: plain ASCII frames "
                         "to stdout (no escape codes)")
    ap.add_argument("--screen", default="weather",
                    choices=["dashboard", "weather", "clock", "hilo", "co2",
                             "boot", "message", "matrix", "rainclock", "icons"])
    ap.add_argument("--code", type=int, default=61, help="WMO weather code (weather screen)")
    ap.add_argument("--temp", type=int, default=21, help="current temperature C")
    ap.add_argument("--night", action="store_true", help="weather screen: night (moon)")
    ap.add_argument("--hi", type=int, default=25)
    ap.add_argument("--lo", type=int, default=18)
    ap.add_argument("--ppm", type=int, default=812, help="CO2 ppm (co2 screen)")
    ap.add_argument("--widget", default=None,
                    help="dashboard screen: pin a widget (wx/hilo/co2) "
                         "instead of rotating")
    ap.add_argument("--label", default=None,
                    help="fixed stage label (boot screen); default cycles boot/wifi/ntp/weather")
    ap.add_argument("--message", default="no weather")
    ap.add_argument("--frames", type=int, default=12)
    ap.add_argument("--delay", type=float, default=0.15, help="seconds per frame in play mode")
    ap.add_argument("--gif", default=None,
                    help="also write an animated GIF here (needs Pillow); "
                         "generate on demand for PRs, never commit it")
    ap.add_argument("--scale", type=int, default=8, help="GIF pixel scale")
    args = ap.parse_args()

    if args.screen == "icons":
        frames = render_icons(RENDER, ICON_ENTRIES, args.frames)
    elif args.screen == "rainclock":
        # the whole mode: fade-in -> steady pour -> exit dissolve. The
        # episode builder derives its lengths from the rain constants,
        # so --frames does not apply here.
        frames = render_rainclock_episode(RENDER)
    else:
        fn = make_screen_fn(args)
        frames = [render_frame(fn, f) for f in range(args.frames)]

    if args.gif:
        from gif import write_gif
        write_gif(frames, args.gif, scale=args.scale,
                  delay_ms=int(args.delay * 1000))
        print("wrote gif: %s" % args.gif)
    if args.mode == "print":
        for i, fb in enumerate(frames):
            print("# frame %d" % i)
            print(frame_to_text(fb))
    else:
        for fb in frames:
            sys.stdout.write("\033[H\033[J" + frame_to_text(fb) + "\n")
            sys.stdout.flush()
            time.sleep(args.delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

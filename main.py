"""Weather clock for the Galactic Unicorn. Runs at boot as /main.py.

Connects to WiFi (credentials in /secrets.py, not committed), syncs the RTC
via NTP (clock on screen), fetches the forecast from open-meteo (no API key
needed), reads a local SCD41 CO2 sensor over I2C (breakout_scd41 is frozen
into Pimoroni's MicroPython), and shows the dashboard: the clock always
visible on the left on plain black, one widget (weather
icon + temp, hi/lo, CO2 ppm) rotating on the right every 8 s. Button A
toggles the
matrix-rain animation mode (fragments of green code falling full-screen),
which then runs for two minutes (a second press stops it early) before the
dashboard resumes. The rain keeps a persistent frame tick across
runs. Board telemetry
(ambient light, die temperature) is logged over UART each pass, and
VSYS once at boot with the radio powered down (GP29 is the Pico W radio's
SPI CS, so it is only measurable with WLAN off). The panel is globally
dimmed to DISPLAY_BRIGHTNESS at boot (gu.set_brightness: a scanout-side
per-channel scale — the framebuffer, the sim and all pens are untouched).
A boot/loading screen is
shown while WiFi connects so the matrix is never blank at startup. The clock
is only drawn when the RTC is trustworthy — NTP-synced at least once
this boot, or already reading >= 2026 (a soft reset keeps the RTC running);
otherwise the dashboard shows "no ntp" instead of a wrong time. If WiFi could
not connect at boot (or drops later) it is retried periodically in the loop,
and a reconnect re-runs the NTP sync. CO2 readings are logged to an
in-RAM timestamped ring (no persistence: any reset or power cycle
rebuilds it from scratch), and the ring untrusts the sensor's readings
for the first minutes after boot — the SCD41 settles on its own
measurement clock, so the widget, the ring and the alarm all stay off
until ~3 min after a reset; the full co2 history screen runs only as
the alarm (fresh reading >= CO2_RED_PPM takes the whole screen and
beeps).

All drawing lives in render.py (pure, board-independent) so it can also run in
the host simulator: python3 sim/sim.py play --screen weather --code 61
Deploy with scripts/deploy.sh (mpremote cp main.py + render.py :).
"""
import gc
import time

import network
import ntptime
from machine import ADC, Pin
from breakout_scd41 import BreakoutSCD41  # frozen into Pimoroni's MicroPython
from pimoroni_i2c import PimoroniI2C

from galactic import GalacticUnicorn
from picographics import PicoGraphics, DISPLAY_GALACTIC_UNICORN
from secrets import LOCATION_LAT, LOCATION_LON, TZ, WIFI_PASSWORD, WIFI_SSID

try:
    from secrets import SCD41_ALTITUDE_M  # optional; 0 = no pressure compensation
except ImportError:
    SCD41_ALTITUDE_M = 0

import render
import matrix
import scenes
import tz
from co2 import Co2Ring
from ntp import NTP_INTERVAL_S, NTP_RETRY_S, NtpSync
from weather import Weather

RTC_TRUST_YEAR = 2026  # an unsynced RP2040 RTC boots at 2021-01-01; a synced one is >= 2026
WIFI_RETRY_S = 60      # retry a failed/dropped wifi connect at most this often
WIDGET_S = 8           # how long each dashboard widget shows before the next
WIDGET_ROLL_SLEEP = 0.02  # the roll's frame pace: 1 px per roll frame
                          # through all H+1 rows (~0.5 s), then back to the
                          # steady 0.2 s pace (the phase counts frames —
                          # time.time() is whole seconds on this build)
DISPLAY_BRIGHTNESS = 0.8  # the panel's global dimmer (scanout-side: scales
                          # every pixel per channel at update() — the fb and
                          # the sim never see it)

# Button A toggles the matrix rain. The pin comes from the frozen galactic
# class — the board's buttons are NOT GP6/7/8/9 (A=0, B=1, C=3, D=6; verified
# on this board via GalacticUnicorn.SWITCH_*). Buttons are active-low.
RAINFALL_BUTTON_PIN = GalacticUnicorn.SWITCH_A
MATRIX_MODE_S = 120    # one press plays the rain this long, unless re-pressed
RAIN_FPS = 30          # target rain-frame rate (render+scanout decide the real one)
RAIN_FRAME_US = 1000000 // RAIN_FPS
BUTTON_DEBOUNCE_MS = 50  # bounce is ~ms; rain-loop polls are ~35 ms apart

# SCD41 on the STEMMA QT / Qwiic connector
I2C_SDA_PIN = 4
I2C_SCL_PIN = 5
SCD41_ADDR = 0x62

gu = GalacticUnicorn()
d = PicoGraphics(display=DISPLAY_GALACTIC_UNICORN)
W, H = gu.WIDTH, gu.HEIGHT

temp_adc = ADC(4)   # RP2040 internal temperature sensor channel
# NB: VSYS via ADC(29)/GP29 is only readable with the radio powered down —
# on the Pico W the CYW43439 uses GP29 as its SPI CS, so with WLAN active
# the VSYS/3 divider reads ~0 V (measured: 4.80 V radio off, 0.05 V on).
# read_vsys() handles the power-down; see main().

WMO = {
    0: "clear", 1: "clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "fog", 51: "drizzle", 53: "drizzle", 55: "drizzle",
    61: "rain", 63: "rain", 65: "heavy rain", 66: "rain", 67: "rain",
    71: "snow", 73: "snow", 75: "heavy snow", 77: "snow",
    80: "showers", 81: "showers", 82: "showers",
    85: "snow", 86: "snow", 95: "storm", 96: "storm", 99: "storm",
}


def show_now(msg):
    """Draw a status message immediately (boot/loading screens), no waiting."""
    render.clear(d, W, H)
    render.draw_message(d, W, H, msg)
    gu.update(d)


boot_frame = 0


def tick_boot(label):
    """One frame of the boot animation (spinner + stage label)."""
    global boot_frame
    render.clear(d, W, H)
    render.draw_boot(d, W, H, label, boot_frame)
    gu.update(d)
    boot_frame += 1


def read_vsys(wlan):
    """VSYS via ADC3/GP29 (1/3 divider), measured with the radio powered
    down: wlan.active(False) releases GP29 from the CYW43439's SPI, the ADC
    is created only then, and the result is the true supply voltage."""
    wlan.active(False)
    time.sleep(0.5)
    vsys = ADC(29).read_u16() * 3 * 3.3 / 65535
    return vsys


ntp_synced = False  # latched: the RTC was synced via NTP at least once this boot


def rtc_trusted():
    """True when the clock may be shown: NTP-synced at least once, or the
    RTC already reads >= RTC_TRUST_YEAR (a soft/watchdog reset keeps the RTC
    running, so it stays trustworthy until NTP re-syncs)."""
    return ntp_synced or time.localtime()[0] >= RTC_TRUST_YEAR


def connect_wifi():
    """Connect WiFi and sync the RTC via NTP; returns wlan (None on failure).
    A successful NTP sync latches the global ntp_synced (see rtc_trusted)."""
    global ntp_synced
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(WIFI_SSID, WIFI_PASSWORD)
    t0 = time.time()
    while not wlan.isconnected() and time.time() - t0 < 20:
        tick_boot("wifi")
        time.sleep(0.5)
    if not wlan.isconnected():
        print("wifi connect failed")
        return None
    print("wifi connected, ip:", wlan.ifconfig()[0])
    for _ in range(3):
        tick_boot("ntp")
        try:
            ntptime.settime()
            ntp_synced = True
            break
        except OSError:
            time.sleep(1)
    print("rtc synced" if ntp_synced else "ntp sync failed", "epoch:", time.time())
    return wlan


# the widget roll's state: [current widget index, dashboard frames since the
# step] — module-level because a wall-clock slot boundary can fall inside a
# show_dashboard call (and across calls)
_roll = [None, 0]


def show_dashboard(seconds):
    """The home screen and the only data screen: the clock always visible on
    the left, ONE widget on the right that rotates on a fixed wall-clock
    cadence (weather icon + temp, hi/lo pair, CO2 readout), each step
    rolling the outgoing widget down and the next in from the top — on
    plain black,
    no backdrop scene (the sparse LED matrix reads those as gap artifacts;
    the widgets carry the screen). Widgets whose backing service has no
    data yet drop out of the rotation instead of drawing blanks; with none
    at all (fresh boot, no wifi) the clock carries the screen alone."""
    end = time.time() + seconds
    frame = 0
    while time.time() < end and not rain_pending():
        # localtime() is UTC on this build — apply the TZ offset ourselves
        t = time.localtime(time.time() + tz.utc_offset(TZ, time.time()))
        wx_now = weather.current()
        ppm = co2.current()
        render.clear(d, W, H)
        if wx_now is not None:
            cur = wx_now["current"]
            widgets = (
                {"kind": "wx", "code": cur["weather_code"],
                 "temp_f": cur["temperature_2m"],
                 "is_day": cur.get("is_day", 1)},
                {"kind": "hilo",
                 "hi": wx_now["daily"]["temperature_2m_max"][0],
                 "lo": wx_now["daily"]["temperature_2m_min"][0]},
            )
        else:
            widgets = ()
        if ppm is not None:
            widgets += ({"kind": "co2", "ppm": ppm},)
        if rtc_trusted():
            # 1 Hz blink from ticks_ms (time.time() is int on this build)
            render.draw_clock(d, W, H, "%02d" % t[3], "%02d" % t[4],
                              time.ticks_ms() % 1000 < 500,
                              x_bounds=(0, render.WIDGET_X0 - 2))
        else:
            # a fresh boot before NTP: a wrong time is worse than a message
            render.draw_message(d, W, H, "no ntp")
        rolling = False
        if widgets:
            # rotate on the wall clock so the widget never depends on how
            # long a pass sleeps; each step rolls the outgoing widget down
            # out of the zone while the next drops in from the top (a
            # fresh boot rolls the first in with nothing outgoing)
            idx = (time.time() // WIDGET_S) % len(widgets)
            if _roll[0] != idx:
                first = _roll[0] is None
                _roll[0] = idx
                _roll[1] = 0
            else:
                _roll[1] += 1
                first = False
            n = _roll[1]
            if n <= H and len(widgets) > 1:
                rolling = True
                if not first:
                    scenes.draw_widget(d, W, H,
                                       widgets[(idx - 1) % len(widgets)],
                                       frame, dy=n)
                scenes.draw_widget(d, W, H, widgets[idx], frame,
                                   dy=n - (H + 1))
            else:
                scenes.draw_widget(d, W, H, widgets[idx], frame)
        gu.update(d)
        frame += 1
        time.sleep(WIDGET_ROLL_SLEEP if rolling else 0.2)


# --- service instances (module level: the view functions read them) ---------
# co2's ring math lives in co2.py, the forecast cache in weather.py; this
# file owns the single instances (and nothing else).

co2 = Co2Ring()
weather = Weather(LOCATION_LAT, LOCATION_LON, TZ)


def show_co2(ppm, seconds, alarm=False, hist=None):
    end = time.time() + seconds
    first = True
    while time.time() < end and not rain_pending():
        render.clear(d, W, H)
        # one view: white centered reading, hue strip along the bottom edge
        render.draw_co2(d, W, H, ppm, hist=hist)
        gu.update(d)
        if first and alarm:
            co2_alarm(ppm)  # beep while the first frame is already on screen
            first = False
        time.sleep(0.2)


# persistent tick of the animation mode: the rain keeps falling across runs
# instead of restarting from a blank matrix
anim_frame = 0


# Button A toggles the matrix rain via a pin IRQ so no press is ever missed
# (an edge can land anywhere between screen frames). The handler only runs
# the debounced edge -> deadline logic — no drawing, formatting or printing
# inside the hard IRQ; the main loop watches the deadline.
rain_button = Pin(RAINFALL_BUTTON_PIN, Pin.IN, Pin.PULL_UP)
matrix_deadline = 0.0        # time.time() epoch when the rain ends; 0 = off
btn_last_press_ms = None     # ticks_ms() of the last accepted press (None:
                             # no accepted edge yet — ticks_ms wraps, so a
                             # literal 0 would poison the first diffs)
rain_exiting = False         # True once the exit dissolve has begun; a
                             # press must not re-arm the deadline mid-ramp
                             # (a late bounce edge >DEBOUNCE_MS after the
                             # press that ended the rain used to re-set the
                             # deadline, cancelling the exit — the animation
                             # froze and rain resumed for another 120 s)


def _rain_button_irq(pin):
    """Take a debounced fresh press and toggle: deadline unset -> set it to
    now + MATRIX_MODE_S (rain on); deadline active -> zero it (rain off)."""
    global matrix_deadline, btn_last_press_ms
    now_ms = time.ticks_ms()
    if btn_last_press_ms is not None and \
            time.ticks_diff(now_ms, btn_last_press_ms) < BUTTON_DEBOUNCE_MS:
        return  # bounce inside the debounce window: ignore
    btn_last_press_ms = now_ms
    if rain_exiting:
        return  # exit ramp in flight: this press must not re-arm
    if matrix_deadline > time.time():
        matrix_deadline = 0.0
    else:
        matrix_deadline = time.time() + MATRIX_MODE_S


def rain_pending():
    """True while button A's rain deadline is in the future — polled per
    frame by every show_* loop so a press mid-rotation ends the screen
    within a frame and the rain takes over immediately (the check used to
    live only at the slot boundaries, which delayed a mid-rotation press
    by up to ~15 s)."""
    return matrix_deadline > time.time()


rain_button.irq(_rain_button_irq, Pin.IRQ_FALLING)


def maybe_show_rain(sensor=None):
    """While button A's rain deadline is in the future, run full-screen
    matrix rain instead of the following data screens, the clock
    poured over the field (matrix.draw_rain_clock) when the RTC is trusted.
    Each rain frame first samples the SCD41 into the history ring (due-
    checked to CO2_INTERVAL_S) so the mode's two-minute takeover keeps the
    ~once-a-minute cadence.
    The show loops bail on the deadline per frame (rain_pending), so this
    starts within a frame of the press, not at the next slot boundary.
    The clock phases in on entry (one fade level every other frame, ~0.3 s)
    and dissolves out on exit the moment it begins (draw_rain_clock's exit:
    no separate pour phase — the field pours over while the ink converts
    pixel by pixel, ending the moment the clock is fully gone). A second press
    zeroes the deadline (the loop notices within a frame and dissolves) and
    the timebox ends the mode on its own. Paces to
    RAIN_FPS by absolute ticks_us deadlines — render+scanout (~32 ms of the
    33 ms budget) decide whether a frame lands on time; when the loop falls
    behind it restarts the schedule instead of burst-catching-up, so fps
    sags briefly rather than speeds up."""
    global matrix_deadline, anim_frame, rain_exiting
    if matrix_deadline <= time.time():
        return
    print("matrix rain: on (%d s or until A again)" % MATRIX_MODE_S)
    # Frame stability: once the pen memo saturates (~2100 entries, ~1 min of
    # rain) the loop allocates nothing, and the frame time is stable; until
    # then new pens and dict growth allocate, so collect once up front.
    # gc.disable() was measured on the board to be a footgun — dict growth
    # ran out of heap within seconds with no collection to reclaim.
    gc.collect()
    next_frame_us = time.ticks_us()
    fade = 0
    dissolve = 0
    while True:
        co2.sample(sensor, time)  # cadence guard: rain may never starve the ring
        past_deadline = time.time() >= matrix_deadline
        if past_deadline:
            # latch the exit: until the dissolve has finished, a press (or a
            # late bounce edge from the one that ended the rain) must not
            # re-arm the deadline and cancel the animation halfway
            rain_exiting = True
            if not rtc_trusted() or \
                    dissolve >= matrix.MATRIX_DISSOLVE_STEPS:
                break
            if anim_frame % 2 == 0:
                dissolve += 1    # the whole exit: ~1 s total
        elif rtc_trusted():
            # 4 dither levels, one every other frame: a ~0.3 s ramp. A step
            # allocates nothing (the Bayer dither just lights more of the
            # existing dim pens — see matrix._BAYER4), so the ramp runs at
            # full fps instead of stuttering; the mode entry's collect
            # covers the only real burst (a level's first masked pixels)
            if fade < matrix.MATRIX_FADE_STEPS and anim_frame % 2 == 0:
                fade += 1
        try:
            if rtc_trusted():
                # rain pours over the clock: localtime() is UTC on this
                # build — apply the tz offset ourselves (same path as
                # show_clock); with the RTC untrusted the rain runs alone
                # rather than show a wrong time (same rule as the
                # rotation's clock-hiding)
                t = time.localtime(time.time() + tz.utc_offset(TZ, time.time()))
                matrix.draw_rain_clock(d, W, H, "%02d" % t[3], "%02d" % t[4],
                                       time.ticks_ms() % 1000 < 500,
                                       anim_frame, fade=fade,
                                       dissolve=dissolve)
            else:
                render.clear(d, W, H)
                matrix.draw_matrix(d, W, H, anim_frame)
        except MemoryError:
            # belt and braces: the pen memo is a rebuildable cache — if a
            # frame ever runs out of heap, drop it (the next frame
            # repopulates it) instead of erroring the whole loop
            matrix._PEN_MEMO.clear()
            gc.collect()
        anim_frame += 1
        gu.update(d)
        next_frame_us = time.ticks_add(next_frame_us, RAIN_FRAME_US)
        delay_us = time.ticks_diff(next_frame_us, time.ticks_us())
        if delay_us > 0:
            time.sleep(delay_us / 1000000.0)
        else:
            next_frame_us = time.ticks_us()
    print("matrix rain: off")
    matrix_deadline = 0.0
    rain_exiting = False       # ramp finished — a fresh press may rain again


# the audible alarm fires at render.CO2_RED_PPM — the same level that turns
# the CO2 font red. SCD41 accuracy is ±(40 ppm + 5%), so the threshold is soft.
ALS_ALARM_MIN = 20     # gu.light() raw 0..4095; dark room established < 20, office lights 20-40

alarm_chs = None


def co2_alarm(ppm):
    """Audible alarm for high CO2, but only when the room has light (i.e.
    someone is around to hear it). Two-voice chirp 660/990/660 Hz: sine on
    the note (ch0), triangle on its fifth (ch1). Note: the synth output must
    be started with gu.play_synth() or nothing is audible, a triggered
    channel sustains until trigger_release(), and frequency must be an int."""
    global alarm_chs
    if ppm < render.CO2_RED_PPM or gu.light() < ALS_ALARM_MIN:
        return
    if alarm_chs is None:
        alarm_chs = [gu.synth_channel(0), gu.synth_channel(1)]
    gu.play_synth()
    for freq in (660, 990, 660):
        alarm_chs[0].configure(waveforms=alarm_chs[0].SINE, frequency=freq,
                               volume=0.16, attack=0.01, decay=0.001,
                               sustain=1.0, release=0.12)
        alarm_chs[1].configure(waveforms=alarm_chs[1].TRIANGLE,
                               frequency=int(freq * 1.5), volume=0.12,
                               attack=0.01, decay=0.001, sustain=1.0,
                               release=0.12)
        alarm_chs[0].trigger_attack()
        alarm_chs[1].trigger_attack()
        time.sleep(0.12)
        alarm_chs[0].trigger_release()
        alarm_chs[1].trigger_release()
        time.sleep(0.12)
    gu.stop_playing()
    print("CO2 ALARM: %d ppm, light %d" % (ppm, gu.light()))


def read_sys():
    """(ALS raw 0..4095, die temp C): gu.light() and the RP2040 temp ADC
    (27 - (V-0.706)/0.001721). Temp is a float — the formula has a
    fractional part (e.g. 27.98 C)."""
    light = gu.light()  # onboard sensor, 0..4095 (float)
    tv = temp_adc.read_u16() * 3.3 / 65535
    temp_c = 27 - (tv - 0.706) / 0.001721
    return light, temp_c


def log_sys():
    """Absolute board readouts over UART (visible in the mpremote REPL)."""
    light, temp_c = read_sys()
    print("sys: light=%d/4095 temp=%.2fC" % (light, temp_c))


def show_text(msg, seconds):
    end = time.time() + seconds
    while time.time() < end and not rain_pending():
        render.clear(d, W, H)
        render.draw_message(d, W, H, msg)
        gu.update(d)
        time.sleep(0.2)


def run_pass(sensor, wx):
    """One loop pass: sample the CO2 sensor, then show the dashboard (the
    clock + one rotating widget — the whole rotation now lives inside the
    dashboard's widget cadence). The co2 strip screen only runs as the
    alarm: a fresh reading at/above CO2_RED_PPM takes the full screen
    (reading + history strip) and beeps, then the dashboard resumes."""
    # sample first: the widget set exists as soon as the sensors do, so the
    # FIRST dashboard pass already carries a co2 widget
    fresh_ppm = co2.sample(sensor, time)
    if fresh_ppm is not None and fresh_ppm >= render.CO2_RED_PPM:
        # the number is the latest raw reading (up to 3 min fresher than
        # the newest committed bucket — that lag lives in the strip only)
        show_co2(co2.current(), 5, alarm=True, hist=co2.history())
    show_dashboard(WIDGET_S)
    maybe_show_rain(sensor)


def main():
    gu.set_brightness(DISPLAY_BRIGHTNESS)
    tick_boot("boot")
    # measure VSYS before the radio comes up (GP29 is the radio's SPI CS
    # once WLAN is active — see read_vsys); re-measuring later would need a
    # wlan.active(False) -> read -> reconnect cycle, ~seconds of wifi down
    pre = network.WLAN(network.STA_IF)
    print("sys: vsys=%.2fV (radio off)" % read_vsys(pre))
    wlan = connect_wifi()  # None on failure — retried in the loop below
    last_wifi_try = time.time()
    if wlan is None:
        show_now("no wifi")
    sensor = None
    try:
        i2c = PimoroniI2C(sda=I2C_SDA_PIN, scl=I2C_SCL_PIN)
        if SCD41_ADDR in i2c.scan():
            sensor = BreakoutSCD41(i2c)
            sensor.start()
            sensor.set_sensor_altitude(SCD41_ALTITUDE_M)
            print("scd41: periodic measurement started, alt %dm"
                  % SCD41_ALTITUDE_M)
        else:
            print("scd41: not found on i2c")
    except Exception as e:
        print("scd41 init failed:", e)
    # re-syncs the RTC every 6 h while the clock runs; a boot sync that
    # failed only defers the first in-loop attempt by the back-off, not
    # a full interval (the clock slot must not blank for hours)
    ntp_svc = NtpSync(NTP_RETRY_S if not ntp_synced else NTP_INTERVAL_S)
    while True:
        # one bad iteration must not kill the clock (a dead loop = blank
        # matrix); show the error and keep rotating
        try:
            if (wlan is None or not wlan.isconnected()) \
                    and time.time() - last_wifi_try >= WIFI_RETRY_S:
                # wifi failed at boot or dropped: keep retrying — a successful
                # connect re-runs NTP (connect_wifi latches ntp_synced)
                last_wifi_try = time.time()
                wlan = connect_wifi()
            if weather.due():
                tick_boot("weather")  # spinner up while urequests blocks
            if weather.refresh_if_due():
                wx = weather.current()
                if wx is not None:
                    cur = wx["current"]
                    print("weather: %dC %s" % (round(cur["temperature_2m"]),
                                                WMO.get(cur["weather_code"], "?")))
            else:
                wx = weather.current()
            if wlan is not None and wlan.isconnected():
                # a synced RTC drifts and DST rolls over — re-sync on a
                # slow cadence, not only at boot/reconnect
                ntp_svc.sync_if_due(time)
            run_pass(sensor, wx)
            # telemetry ties to the data screens; the rain below doesn't log
            log_sys()
            # a press mid-rotation makes every show loop bail within a
            # frame (see rain_pending), so this runs almost immediately
            maybe_show_rain(sensor)
        except Exception as e:
            print("loop error:", e)
            # the first thing on screen must say *what* failed — the board
            # itself is the only REPL that always captures this
            show_text("err %s" % type(e).__name__[:9], 5)


if __name__ == "__main__":
    main()

"""Earth Scout firmware.

Boot: keypad LED on at once, boot screen, then load.
Ready: "Push to Measure". SELECT reads the SHT40 (air temp/humidity) and takes
a TDR measurement, and shows the values; SELECT again measures again.

Power: the sensor's 12 V supply is OFF except during a measurement, which is
always: power on -> read ID (I!) -> start measurement (C!) -> read data (D0!)
-> power off.

Standby: after 3 minutes without a key press the display turns off and the
keypad LED flashes; any key wakes the display (that press is not acted on).

The hardware self-test lives in selftest.py.
"""
import time
import machine
from machine import Pin, I2C

import pinmap
import datalog
import ota
import settings
from version import FIRMWARE_VERSION

_T0 = time.ticks_ms()
import power
power.release_holds()       # pins held through deep sleep (no-op after a normal reset)
if not power.woke_from_timer():          # logging wake-ups stay dark
    Pin(pinmap.KEYPAD_LED, Pin.OUT, value=1)    # LED first, before anything slow

import sys
from drivers.ssd1306 import SSD1306
from drivers import times_large, times_small, special_characters, icons

# Result screens, switched with UP / DOWN. Each row:
# (source, index, label, unit, decimals, draw degree sign before unit)
# source "soil" = index into the TDR's five values (value 3, index 2, is not
# shown), "air" = index into the SHT40 reading (0 = temp C, 1 = RH %).
PAGES = (
    (
        ("soil", 0, "VWC", "%", 1, False),
        ("soil", 3, "Bulk EC", "uS/cm", 0, False),
        ("soil", 4, "Pore EC", "uS/cm", 0, False),
    ),
    (
        ("air", 0, "Air Temp", "C", 1, True),
        ("air", 1, "Humidity", "%", 1, False),
        ("soil", 1, "Soil Temp", "C", 1, True),
    ),
)
ROW_TOP = 11        # first row's top y, below the status icons
ROW_PITCH = 17      # row spacing: 11 px digits + underline + gap

# CPU clock after the boot screen is up (the board boots at 240 MHz). Keep it
# at 80 MHz or more: at 80 MHz and above the peripheral clock stays 80 MHz, so
# I2C and the 1200 baud SDI-12 UART are unaffected. 40 MHz worked in tests but
# 20 MHz broke the USB serial link. 0 = leave at the boot frequency.
CPU_FREQ_MHZ = 80

SENSOR_ADDR = "0"
SENSOR_STARTUP_MS = 300     # sensor answers ~270 ms after power-on; the
                            # driver's command retries cover any slower start
BOOT_MIN_MS = 1500          # keep the boot screen up at least this long (0 = off)
NOTICE_MS = 2500            # same for the logging notices shown instead of it
LOG_STARTED = ("Logging Started", "")
LOG_DONE = ("Logging", "Complete")              # (large line, small line)
LOG_INTERRUPTED = ("Logging", "Interrupted")
LOG_STARTED_MS = 10000      # "Logging Started" stays up this long, then display off + sleep
LOG_DONE_MS = 10000         # "Logging Complete" after the last reading, then display off + sleep
LOG_DONE_AGAIN_MS = 5000    # same notice on a later key press / power-on
LOG_PROGRESS_MS = 5000      # "Logging / n of m done" after a key press during a session

# Standby: after this long without a key press the display turns off and the
# keypad LED flashes (BLINK_ON_MS every BLINK_PERIOD_MS). Any key wakes it.
DISPLAY_TIMEOUT_MS = 3 * 60 * 1000
BLINK_PERIOD_MS = 2000
BLINK_ON_MS = 60
# Deep sleep: this long after the display went off (and no phone connected or
# talking) the board goes into deep sleep. Any key wakes it with a full restart;
# BLE and USB are off while it sleeps.
DEEP_SLEEP_TIMEOUT_MS = 3 * 60 * 1000

# Battery icon by voltage: first row whose threshold the voltage reaches.
BATTERY_LEVELS = (
    (4.2, icons.BATTERY_FULL),
    (4.0, icons.BATTERY_2),
    (0.0, icons.BATTERY_1),
)

# Status icons shown at the top.
BATTERY_ICON = icons.BATTERY_FULL
BLE_ICON = icons.BLE_DISCONNECTED       # BLE_CONNECTED while a phone is connected

# Operating mode, not saved: the unit always boots in On-Demand mode.
#   "O" On-Demand: keypad works, SELECT measures.
#   "M" Meter+: keypad disabled, the phone starts measurements with {MES}.
MODE = "O"
LAST_DATA = None        # last {MES} data reply, resent by {RES} (none since power-on)
LOG_REQUEST = None      # (log_id, zone_id, count, duration) from {MOD,L,...}, started by the main loop
OTA_REBOOT = False      # set when an update is armed: the main loop resets after the reply
OTA_MIN_BATTERY_V = 3.8 # refuse to start an update below this (3 AA: ~3.8-4.5 V); tune on the bench
_updater = ota.Updater()

# {RTC, unix_time}: accepted range (2020..2100). MicroPython on the ESP32 counts
# seconds from 2000-01-01, so unix time is shifted by EPOCH_OFFSET (0 if a port uses 1970).
RTC_MIN = 1577836800
RTC_MAX = 4102444800
EPOCH_OFFSET = 946684800 if time.gmtime(0)[0] == 2000 else 0

W = pinmap.OLED_WIDTH
H = pinmap.OLED_HEIGHT
_display = None


def log(msg):
    print("[%5d ms] %s" % (time.ticks_diff(time.ticks_ms(), _T0), msg))


# ---------- Screens ----------

def center(d, s, y, font):
    d.text(s, (W - d.text_width(s, font)) // 2, y, 1, font)


def status_bar(d):
    """Battery icon top right, BLE icon to its left."""
    bw = d.text_width(BATTERY_ICON, special_characters)
    ew = d.text_width(BLE_ICON, special_characters)
    bx = W - bw - 2
    d.text(BATTERY_ICON, bx, 1, 1, special_characters)
    d.text(BLE_ICON, bx - ew - 4, 1, 1, special_characters)


def draw_boot(d):
    d.fill(0)
    center(d, "Earth Scout", 14, times_large)
    center(d, "Loading...", 36, times_small)
    center(d, "v" + FIRMWARE_VERSION, 51, times_small)
    d.show()


def draw_ready(d):
    d.fill(0)
    status_bar(d)
    center(d, "Push to Measure", (H - 18) // 2, times_large)
    d.show()


def draw_meter_plus(d):
    """Meter+ mode: the phone drives the device, the keypad does nothing."""
    d.fill(0)
    status_bar(d)
    center(d, "Meter+ Mode", 16, times_large)
    center(d, "keypad disabled", 40, times_small)
    d.show()


def draw_measuring(d):
    d.fill(0)
    status_bar(d)
    center(d, "Measuring...", (H - 18) // 2, times_large)
    d.show()


def draw_message(d, line1, line2):
    d.fill(0)
    status_bar(d)
    center(d, line1, 20, times_large)
    center(d, line2, 42, times_small)
    d.show()


def draw_result(d, page, vals, air):
    """One result page: per row a small label (with unit) at the left, the
    value in the large font at the right, and a line under the pair.
    vals = TDR values, air = (temp, rh) or None; a missing value shows "--"."""
    d.fill(0)
    status_bar(d)
    d.text("%d/%d" % (page + 1, len(PAGES)), 4, 1, 1, times_small)
    y = ROW_TOP
    fahrenheit = settings.get("temp_units") == "F"
    dsm = settings.get("ec_units") == "dS/m"
    for source, idx, label, unit, decimals, degree in PAGES[page]:
        src = vals if source == "soil" else air
        # the table is in C and uS/cm; convert to the user's units
        if unit == "C" and fahrenheit:
            unit = "F"
            conv = lambda v: v * 9 / 5 + 32
        elif unit == "uS/cm" and dsm:
            unit, decimals = "dS/m", 3
            conv = lambda v: v / 1000
        else:
            conv = lambda v: v
        if src and idx < len(src):
            text = "%.*f" % (decimals, conv(src[idx]))
        else:
            text = "--"
        # small text baselines match the digits (large digits sit at y+2..y+12)
        d.text(label, 4, y + 4, 1, times_small)
        # value, then degree sign (if any) and unit, right-aligned as a group
        dw = d.text_width(icons.DEGREE, special_characters) + 1 if degree else 0
        uw = d.text_width(unit, times_small)
        x = W - 4 - uw - dw - 2 - d.text_width(text, times_large)
        x = d.text(text, x, y, 1, times_large) + 2
        if degree:
            x = d.text(icons.DEGREE, x, y + 4, 1, special_characters) + 1
        d.text(unit, x, y + 4, 1, times_small)
        d.hline(2, y + 14, W - 4, 1)
        y += ROW_PITCH
    d.show()


# ---------- Battery ----------

def update_battery(bat):
    """Read the battery and pick the icon for it."""
    global BATTERY_ICON
    v = bat.voltage()
    for threshold, icon in BATTERY_LEVELS:
        if v >= threshold:
            BATTERY_ICON = icon
            break
    log("battery %.2f V" % v)
    return v


# ---------- BLE commands ----------

def ble_name(ble):
    """Advertised name: the user's name as given, or the default plus the
    chip serial so several devices can be told apart."""
    name = settings.get("ble_name")
    if name == settings.DEFAULTS["ble_name"]:
        return ble.with_serial(name)
    return name


def handle_command(cmd, bat, ble):
    """Run one {NAME, arg, ...} command from the phone.

    Returns (reply, changed): the text to send back and whether a setting
    or the mode changed (the display needs a redraw). reply None means
    "take a measurement now" ({MES}); the caller sends the data.
        {MOD}                  current mode            -> {OK, O} or {OK, M}
        {MOD, M} / {MOD, O}    Meter+ / On-Demand mode -> {OK}
        {MOD, L, log_id, zone_id, 10, 3600}   logging: 10 readings over 3600 s into <log_id>.txt
                               -> {OK}, then logs and sleeps; {ERR, EXISTS} if that log exists
        {OTA, BEGIN, size, sha256[, T]} / {OTA, END[, T]} / {OTA, ABORT}   (T = transfer test: no reboot;
                               without an idle slot the data is only hashed, not stored)
                               (image data: binary BLE characteristic)
                               firmware update, see ota.py and docs/ota.md
        {MES}                  measure (switches to Meter+ mode first)
        {RTC, 1796687051}      set the clock (unix time, UTC) -> {OK}
        {RES}                  resend the last {MES} data -> {OK, ...} or {ERR, NODATA}
        {BAT}                  battery voltage         -> {OK, 3.500V}
        {FWV}                  firmware version        -> {OK, 5.1.1}
        {RST}                  settings to defaults    -> {OK}
        {LNG, english}         language                -> {OK}
        {UNT, F, dS/m}         temperature, EC units   -> {OK}
        {BTN, SOILCB-000005}   BLE name                -> {OK}
    Anything else gets {ERR, UNKNOWN} (or {ERR, ARGS} / {ERR, VALUE}).
    """
    parts = [p.strip() for p in cmd[1:-1].split(",")]
    name, args = parts[0].upper(), parts[1:]
    nargs = len(args)
    ok = "{OK}"
    global MODE, LOG_REQUEST
    if name == "MOD" and nargs == 0:
        return "{OK, %s}" % MODE, False
    if name == "MOD" and nargs == 1:
        m = args[0].upper()
        if m not in ("M", "O"):
            return "{ERR, VALUE}", False
        changed = m != MODE
        MODE = m
        return ok, changed
    if name == "MOD" and nargs == 5 and args[0].upper() == "L":
        log_id, zone_id = args[1], args[2]
        try:
            count, duration = int(args[3]), int(args[4])
        except ValueError:
            return "{ERR, VALUE}", False
        if not (datalog.valid(count, duration) and datalog.valid_id(log_id)
                and datalog.valid_id(zone_id)):
            return "{ERR, VALUE}", False
        if datalog.log_exists(log_id):
            return "{ERR, EXISTS}", False       # log files are kept until the mobile deletes them
        LOG_REQUEST = (log_id, zone_id, count, duration)
        return ok, False
    if name == "MOD" and nargs == 5:
        return "{ERR, VALUE}", False
    if name == "MES" and nargs == 0:
        changed = MODE != "M"
        MODE = "M"
        return None, changed
    if name == "RES" and nargs == 0:
        return (LAST_DATA or "{ERR, NODATA}"), False
    if name == "RTC" and nargs == 1:
        try:
            t = int(args[0])
        except ValueError:
            return "{ERR, VALUE}", False
        if not RTC_MIN <= t < RTC_MAX:
            return "{ERR, VALUE}", False
        y, mo, day, h, mi, s, wd, _ = time.gmtime(t - EPOCH_OFFSET)
        machine.RTC().datetime((y, mo, day, wd, h, mi, s, 0))
        log("RTC set to %04d-%02d-%02d %02d:%02d:%02d UTC" % (y, mo, day, h, mi, s))
        return ok, False
    if name == "BAT" and nargs == 0:
        return "{OK, %.3fV}" % update_battery(bat), False
    if name == "FWV" and nargs == 0:
        return "{OK, %s}" % FIRMWARE_VERSION, False
    if name == "RST" and nargs == 0:
        settings.reset()
        ble.set_name(ble_name(ble))
        return ok, True
    if name == "LNG" and nargs == 1:
        lang = settings.match("language", args[0])
        if lang and settings.set("language", lang):
            return ok, True
        return "{ERR, VALUE}", False
    if name == "UNT" and nargs == 2:
        temp = settings.match("temp_units", args[0])
        ec = settings.match("ec_units", args[1])
        if temp and ec and settings.set_many({"temp_units": temp, "ec_units": ec}):
            return ok, True
        return "{ERR, VALUE}", False
    if name == "BTN" and nargs == 1:
        if settings.set("ble_name", args[0]):
            ble.set_name(ble_name(ble))
            return ok, False
        return "{ERR, VALUE}", False
    if name == "OTA" and nargs >= 1:
        return ota_command(args, bat), False
    if name in ("MOD", "MES", "RES", "RTC", "OTA", "BAT", "FWV", "RST", "LNG", "UNT", "BTN"):
        return "{ERR, ARGS}", False
    return "{ERR, UNKNOWN}", False


# ---------- Measurement ----------

def read_air(sht):
    """Air (temp C, RH %) from the SHT40, or None on an error."""
    try:
        t, rh = sht.read()
        log("air %.1f C, %.0f %%" % (t, rh))
        return t, rh
    except Exception as e:
        log("SHT40 error: %r" % e)
        return None


def take_measurement(sdi):
    """power on -> read ID -> start measurement -> read data -> power off.

    Returns the list of values, or None. The sensor is always powered off
    again, even on an error. Blocks for the whole sequence (~2-3 s).
    """
    try:
        info = None
        for attempt in range(2):
            sdi.power_on(SENSOR_STARTUP_MS)
            info = sdi.identify(SENSOR_ADDR)
            if info:
                break
            log("sensor ID: no answer (attempt %d)" % (attempt + 1))
            sdi.power_off()
            time.sleep_ms(300)
        if not info:
            return None
        log("sensor %s %s v%s" % (info["vendor"], info["model"], info["version"]))
        return sdi.read_measurement(SENSOR_ADDR)
    finally:
        sdi.power_off()


def take_log_measurement(sdi):
    """Like take_measurement() for logging: returns (sensor_id, raw_data).
    sensor_id = the sensor's I! answer (None: sensor does not answer, no S section),
    raw_data = its D0! answer such as "0+12.3+4.5", or None if the measurement failed."""
    try:
        sid = None
        for attempt in range(2):
            sdi.power_on(SENSOR_STARTUP_MS)
            sid = sdi.identify_raw(SENSOR_ADDR)
            if sid:
                break
            log("sensor ID: no answer (attempt %d)" % (attempt + 1))
            sdi.power_off()
            time.sleep_ms(300)
        if not sid:
            return None, None
        vals = sdi.read_measurement(SENSOR_ADDR)
        return sid, (sdi.raw_data if vals else None)
    finally:
        sdi.power_off()


def ota_command(args, bat):
    """{OTA, BEGIN, size, sha256}, {OTA, END}, {OTA, ABORT}. The image itself arrives as
    binary frames on the OTA data characteristic (drained in the main loop, see ota.py)."""
    global OTA_REBOOT
    sub, n = args[0].upper(), len(args)
    try:
        if sub == "BEGIN" and n in (3, 4):
            if datalog.load():
                return "{ERR, BUSY}"            # a logging session is running
            test = n == 4 and args[3].upper() == "T"    # {OTA, BEGIN, size, sha, T}: transfer test
            if n == 4 and not test:
                return "{ERR, ARGS}"
            if not test and bat.voltage() < OTA_MIN_BATTERY_V:
                return "{ERR, BATT}"
            _updater.begin(int(args[1]), args[2], test)
            log("OTA begin: %d bytes" % _updater.size)
            return "{OK}"
        if sub == "END" and n == 2 and args[1].upper() == "T":
            _updater.end(arm=False)             # transfer test: verified, but not armed, no reboot
            log("OTA test transfer verified")
            return "{OK}"
        if sub == "END" and n == 1:
            _updater.end()
            OTA_REBOOT = True                   # the main loop resets after the reply
            log("OTA image verified, restarting into it")
            return "{OK}"
        if sub == "ABORT" and n == 1:
            _updater.abort()
            return "{OK}"
    except ota.OTAError as e:
        return "{ERR, %s}" % e
    except (ValueError, OSError):
        return "{ERR, VALUE}"
    return "{ERR, ARGS}"


def log_reading(state, sht, sdi, bat):
    """One logging mode reading: battery + SHT40 + TDR, appended to the log file.
    Returns True while more readings are due."""
    stamp = datalog.begin_reading(state)    # waits for the due time
    try:
        batt = bat.voltage()                # at rest, before the sensor's 12 V converter loads it
    except Exception as e:
        log("battery error: %r" % e)
        batt = None
    air = read_air(sht)
    sid, raw = take_log_measurement(sdi)
    more = datalog.record(state, stamp, sid, SENSOR_ADDR, raw, air, batt)
    log("logged reading %d/%d: %s %s" % (state["done"], state["count"], sid, raw))
    return more


def show_and_sleep(i2c, notice, ms, timer_ms=None):
    """Show a two-line notice for ms, switch the display off and deep sleep
    (keys wake it; timer_ms also wakes it, for the next logging reading)."""
    d = SSD1306(i2c, pinmap.OLED_ADDR, W, H, rotate=pinmap.OLED_ROTATE)
    draw_message(d, *notice)
    time.sleep_ms(ms)
    d.poweroff()
    power.wait_keys_released()      # a held key would wake the board again at once
    power.deep_sleep(timer_ms)


def data_reply(vals, air):
    """{MES} answer, always in C and uS/cm (the app converts):
    {OK, VWC, BulkEC, PoreEC, SoilTemp, AirTemp, RH}; "--" for a missing air reading."""
    a = "%.1f" if air else "%s"
    t, rh = air if air else ("--", "--")
    return ("{OK, %.1f, %.0f, %.0f, %.1f, " + a + ", " + a + "}") % (
        vals[0], vals[3], vals[4], vals[1], t, rh)


# ---------- Application ----------

def main():
    global _display, BLE_ICON, LAST_DATA, LOG_REQUEST
    i2c = I2C(pinmap.I2C_ID, scl=Pin(pinmap.I2C_SCL), sda=Pin(pinmap.I2C_SDA),
              freq=pinmap.I2C_FREQ)
    settings.load()             # user settings from settings.json (defaults if none)
    from drivers.sdi12 import SDI12
    from drivers.sht40 import SHT40
    from drivers.battery import Battery
    sht = SHT40(i2c, pinmap.SHT40_ADDR)
    bat = Battery(pinmap.BATTERY_ADC, pinmap.BATTERY_DIVIDER)
    sdi = SDI12(pinmap.SDI12_UART_ID, pinmap.SDI12_TX, pinmap.SDI12_RX,
                pinmap.SDI12_DIR, pinmap.SDI12_INVERTED, pinmap.NEN_12V,
                pinmap.SDI12_DIR_TX_LEVEL)      # sensor supply starts OFF

    # Logging mode: a session left its state file behind
    notice = None
    notice_ms = NOTICE_MS
    state = datalog.load()
    if state:
        if CPU_FREQ_MHZ:
            machine.freq(CPU_FREQ_MHZ * 1_000_000)
        if power.woke_from_timer():
            # scheduled reading: no display, no BLE; measure, log, sleep again
            if log_reading(state, sht, sdi, bat):
                power.deep_sleep(timer_ms=datalog.next_delay_ms(state))
            datalog.clear()             # that was the last reading
            datalog.mark_done()         # a later key press / power-on shows it again
            show_and_sleep(i2c, LOG_DONE, LOG_DONE_MS)      # then keys only
        elif power.woke_from_key():
            # a key during a session: progress for a moment, then back to sleep
            log("key during logging, %d of %d readings done" % (state["done"], state["count"]))
            show_and_sleep(i2c, ("Logging", "%d of %d done" % (state["done"], state["count"])),
                           LOG_PROGRESS_MS, datalog.next_delay_ms(state))
        else:
            datalog.clear()             # power cycled or reset during a session
            notice = LOG_INTERRUPTED
    elif datalog.take_done():
        notice = LOG_DONE               # finished earlier; shown again once
        notice_ms = LOG_DONE_AGAIN_MS

    d = _display = SSD1306(i2c, pinmap.OLED_ADDR, W, H, rotate=pinmap.OLED_ROTATE)
    if notice:
        draw_message(d, *notice)
    else:
        draw_boot(d)
    log("boot screen up, firmware v%s" % FIRMWARE_VERSION if d.present
        else "no display found, running without it (firmware v%s)" % FIRMWARE_VERSION)
    if CPU_FREQ_MHZ:
        machine.freq(CPU_FREQ_MHZ * 1_000_000)  # after the fast boot, save power
        log("cpu %d MHz" % (machine.freq() // 1_000_000))

    from drivers.keypad import Keypad, SELECT, UP, DOWN
    from drivers.ble import BLEUart
    kp = Keypad()
    kp.led_on()                 # Keypad() resets the LED pin; turn it back on
    if power.woke_from_deep_sleep():
        log("woke from deep sleep")
        kp.wait_release(2000)   # the wake-up key press must not act as a command
    update_battery(bat)

    wait = (notice_ms if notice else BOOT_MIN_MS) - time.ticks_diff(time.ticks_ms(), _T0)
    if wait > 0:
        time.sleep_ms(wait)
    draw_ready(d)
    log("ready")
    name = settings.get("ble_name")
    if name == settings.DEFAULTS["ble_name"]:
        name = BLEUart.with_serial(name)
    ble = BLEUart(name)         # advertises from now on, also in standby
    log("BLE advertising as '%s'" % ble.name)
    if ota.mark_valid():        # first boot of a new image that got this far: keep it
        log("firmware image marked valid")
    last_activity = time.ticks_ms()
    standby = False
    vals = air = None           # last measurement, shown on the result pages
    page = 0
    screen = "ready"            # what is on the display: ready / result / fail
    phone = False
    sleep_since = last_activity     # start of the standby period (deep sleep timer)
    ota_pct = 0                     # progress shown during a firmware update

    def redraw():
        if screen == "result":
            draw_result(d, page, vals, air)
        elif screen == "fail":
            draw_message(d, "No reading", "Push to retry")
        elif MODE == "M":
            draw_meter_plus(d)
        else:
            draw_ready(d)

    def wake():
        """Leave standby: fresh ready (or Meter+) screen, display and LED on."""
        nonlocal standby, vals, screen
        standby = False
        vals = None
        screen = "ready"
        update_battery(bat)
        if not d.reconnect():           # re-initialise; retry a missing display
            log("no display on wake")
        redraw()                        # fresh screen while the panel is still off
        d.poweron()
        kp.led_on()

    def measure():
        """SHT40 + TDR measurement with the Measuring... screen; the result is
        left in vals / air. Blocks ~2-3 s."""
        nonlocal vals, air, last_activity
        update_battery(bat)             # at rest, before the sensor loads it
        draw_measuring(d)
        air = read_air(sht)             # before the sensor's 12 V converter warms things
        vals = take_measurement(sdi)
        log("measurement: %s" % (vals,))
        last_activity = time.ticks_ms()     # the measurement took a while

    while True:
        now = time.ticks_ms()

        # BLE: connection icon and commands from the phone
        if ble.connected != phone:
            phone = ble.connected
            BLE_ICON = icons.BLE_CONNECTED if phone else icons.BLE_DISCONNECTED
            log("phone %s" % ("connected" if phone else "disconnected"))
            if not standby:
                redraw()
        if _updater.active:
            # firmware image frames: store them and ack; no sleeping while data is queued
            raw = ble.read_ota()
            while raw is not None:
                ack = _updater.feed(raw)
                if ack:
                    ble.send_ota_ack(ack)
                raw = ble.read_ota()
                last_activity = now
            pct = _updater.written * 100 // _updater.size if _updater.size else 0
            if pct >= ota_pct + 10 and not standby:
                ota_pct = pct
                draw_message(d, "Updating", "%d %%" % pct)
            if not phone:
                _updater.abort()                # the phone went away: forget the partial image
                log("OTA aborted: phone disconnected")
                if not standby:
                    redraw()
        cmd = ble.read_command()
        if phone or cmd:
            sleep_since = now           # a connected phone keeps the board awake
        if cmd:
            log("BLE command %s" % cmd)
            old_mode = MODE
            reply, changed = handle_command(cmd, bat, ble)
            if MODE != old_mode:
                vals = None             # a mode change returns to the ready screen
                screen = "ready"
            if reply is None:
                # {MES}: measure (the mode is already Meter+), then send the data
                if standby:
                    wake()
                    last_activity = now
                measure()
                screen = "ready"
                redraw()                # back to the Meter+ Mode screen
                reply = data_reply(vals, air) if vals else "{ERR, MEAS}"
                if vals:
                    LAST_DATA = reply
            elif changed and not standby:
                redraw()                # new units / mode show at once
            ble.send(reply)
            log("BLE reply %s" % reply)
            if cmd[:14].upper().startswith("{OTA") and reply == "{OK}" and not standby:
                if "BEGIN" in cmd[:14].upper():
                    ota_pct = 0
                    draw_message(d, "Updating", "0 %")
                elif OTA_REBOOT:
                    draw_message(d, "Restarting", "")
            if OTA_REBOOT:
                time.sleep_ms(500)              # let the reply go out
                ble.deinit()
                machine.reset()                 # hard reset: boots the new image

            if LOG_REQUEST:
                # {MOD,L,log_id,zone_id,count,duration}: first reading now, then sleep between readings
                log_id, zone_id, count, duration = LOG_REQUEST
                LOG_REQUEST = None
                if standby:
                    wake()
                draw_message(d, *LOG_STARTED)
                t_shown = time.ticks_ms()
                state = datalog.start(log_id, zone_id, count, duration)
                log("logging started: %s / %s, %d readings over %d s" % (log_id, zone_id, count, duration))
                if log_reading(state, sht, sdi, bat):
                    # keep the message up LOG_STARTED_MS in total (also lets the reply go out)
                    left = LOG_STARTED_MS - time.ticks_diff(time.ticks_ms(), t_shown)
                    time.sleep_ms(max(300, left))
                    d.poweroff()
                    kp.led_off()
                    ble.deinit()
                    power.deep_sleep(timer_ms=datalog.next_delay_ms(state))
                datalog.clear()                 # a single reading: the session is already over
                datalog.mark_done()
                kp.led_off()
                ble.deinit()
                show_and_sleep(i2c, LOG_DONE, LOG_DONE_MS)      # then keys only

        key = kp.get_key()
        if key:
            last_activity = now
            if not standby and not d.present and d.reconnect():
                log("display is back")  # it was missing; the key below still acts
                redraw()
            if standby:
                # Any key wakes the display; the press itself is not acted on
                wake()
                log("woke on %s" % key)
            elif MODE == "M":
                pass                    # Meter+ mode: keypad disabled
            elif key == SELECT:
                measure()
                page = 0
                screen = "result" if vals else "fail"
                redraw()
            elif key in (UP, DOWN) and vals:
                # switch result page (wraps around)
                page = (page + (1 if key == DOWN else -1)) % len(PAGES)
                draw_result(d, page, vals, air)
                log("page %d" % (page + 1))
        elif not standby and time.ticks_diff(now, last_activity) >= DISPLAY_TIMEOUT_MS:
            standby = True
            sleep_since = now
            d.poweroff()
            log("display off after %d s idle, standby" % (DISPLAY_TIMEOUT_MS // 1000))
        if standby and time.ticks_diff(now, sleep_since) >= DEEP_SLEEP_TIMEOUT_MS:
            log("deep sleep after %d s in standby" % (DEEP_SLEEP_TIMEOUT_MS // 1000))
            kp.led_off()
            sdi.power_off()
            ble.deinit()
            power.deep_sleep()          # does not return; a key restarts the firmware
        if standby:
            # short LED flash every BLINK_PERIOD_MS shows the device is alive
            if time.ticks_diff(now, last_activity) % BLINK_PERIOD_MS < BLINK_ON_MS:
                kp.led_on()
            else:
                kp.led_off()
            time.sleep_ms(20)
        elif not _updater.active:
            time.sleep_ms(10)               # during an update: poll flat out, data arrives in bursts


def show_error(e):
    sys.print_exception(e)
    if _display is not None:
        try:
            _display.fill(0)
            center(_display, "Error", 14, times_large)
            center(_display, str(e)[:20], 38, times_small)
            _display.show()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        show_error(e)

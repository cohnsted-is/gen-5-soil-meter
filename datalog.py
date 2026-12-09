"""Logging mode: the log file and the session state that survives deep sleep.

A session is {MOD,L,count,duration}: `count` readings spread evenly over
`duration` seconds: the interval is duration / count, the first reading is taken at
once and the last one (count - 1) intervals later. Between readings the board sleeps; every wake-up the firmware reads,
appends one line to log.csv, and sleeps again until the next reading is due.

logstate.json exists only while a session is running. If the firmware boots
and finds it without a timer wake-up (power cycle or reset), the session was
interrupted. log.csv is kept; the next session overwrites it.

Reading n is due at start + n * duration / count, measured against the
RTC clock (ms resolution), so the readings do not drift by the time they take.
The sleep ends early (the "lead", self-adjusting) and the firmware waits out the
rest, so the reading starts on its due time; the log time is that start time.
"""
import json
import os
import time

STATE_FILE = "logstate.json"
LOG_FILE = "log.csv"
HEADER = "n,time,battery_V,vwc,bulk_ec,pore_ec,soil_temp,air_temp,rh\n"
MIN_INTERVAL_S = 10         # a reading takes ~3 s plus boot; keep some margin
MAX_COUNT = 10000
DEBUG = False               # True: logdbg.csv gets n, lateness (ms), lead (ms) per wake-up
LEAD_MS = 3000              # initial: wake this long before a reading is due
MIN_LEAD_MS = 500
MAX_LEAD_MS = 30000
EARLY_TARGET_MS = 300       # aim to wake this early, then wait for the due time
# MicroPython on the ESP32 counts from 2000-01-01; the log uses unix time (1970)
_EPOCH_OFFSET = 946684800 if time.gmtime(0)[0] == 2000 else 0


def valid(count, duration):
    return 1 <= count <= MAX_COUNT and duration >= count * MIN_INTERVAL_S


def _save(state):
    with open(STATE_FILE + ".tmp", "w") as f:
        json.dump(state, f)
    os.rename(STATE_FILE + ".tmp", STATE_FILE)      # atomic


def load():
    """The running session's state dict, or None."""
    try:
        with open(STATE_FILE) as f:
            s = json.load(f)
        if s["done"] < s["count"]:
            return s
    except (OSError, ValueError, KeyError):
        pass
    return None


def now_ms():
    """Unix time in ms from the RTC (needs {RTC} to have been sent)."""
    return time.time_ns() // 1_000_000 + _EPOCH_OFFSET * 1000


def _due_ms(s, n):
    """When reading n (0-based) is due."""
    return s["start"] + n * s["duration"] * 1000 // s["count"]


def start(count, duration):
    """Begin a session: empty log file with header, state saved. Returns the state.
    The first reading is due now."""
    with open(LOG_FILE, "w") as f:
        f.write(HEADER)
    if DEBUG:
        with open("logdbg.csv", "w") as f:
            f.write("n,late_ms,lead_ms\n")
    s = {"count": count, "duration": duration, "done": 0, "start": now_ms(), "lead": LEAD_MS}
    _save(s)
    return s


def clear():
    """End the session (the log file stays)."""
    try:
        os.remove(STATE_FILE)
    except OSError:
        pass


def begin_reading(s):
    """Call right after a timer wake-up, before measuring. Waits (short sleeps)
    until the reading is due, so it starts on schedule even though the wake-up
    came early, and learns how early or late the wake-ups come: the sleep
    shortens or lengthens by the error seen, so a slow or fast sleep timer and
    the boot time are compensated. Returns the start time in ms (unix)."""
    due = _due_ms(s, s["done"])
    now = now_ms()
    late = now - due                    # negative = woke early
    if s["done"] > 0:                   # (the first reading starts at once)
        s["lead"] = min(MAX_LEAD_MS, max(MIN_LEAD_MS, s["lead"] + late + EARLY_TARGET_MS))
        if DEBUG:
            with open("logdbg.csv", "a") as f:
                f.write("%d,%d,%d\n" % (s["done"] + 1, late, s["lead"]))
    if late < 0:
        time.sleep_ms(-late)
        now = due
    return now


def record(s, stamp_ms, vals, air, batt=None):
    """Append the reading (vals = TDR list or None, air = (temp, rh) or None,
    batt = battery volts or None) taken from stamp_ms (unix ms).
    Returns True while more readings are due."""
    n = s["done"]
    b = "%.3f" % batt if batt else "--"
    if vals:
        soil = "%.1f,%.0f,%.0f,%.1f" % (vals[0], vals[3], vals[4], vals[1])
    else:
        soil = "--,--,--,--"
    a = "%.1f,%.1f" % air if air else "--,--"
    with open(LOG_FILE, "a") as f:
        f.write("%d,%d,%s,%s,%s\n" % (n + 1, (stamp_ms + 500) // 1000, b, soil, a))
    s["done"] = n + 1
    _save(s)
    return s["done"] < s["count"]


def next_delay_ms(s):
    """How long to deep-sleep: until the next reading is due, minus the lead
    (waking early; begin_reading() waits out the rest). At least 100."""
    return max(100, _due_ms(s, s["done"]) - now_ms() - s["lead"])

# Marker left when a session finished: the next boot (key press or power cycle)
# shows "Logging Complete" once more. See take_done().
DONE_FILE = "logdone"


def mark_done():
    with open(DONE_FILE, "w") as f:
        f.write("1")


def take_done():
    """True once after a session finished; the marker is removed."""
    try:
        os.remove(DONE_FILE)
        return True
    except OSError:
        return False


def test():
    """Schedule, validation and log format with temporary files; the user's
    log and any running session are left alone."""
    global LOG_FILE, STATE_FILE
    ok = True
    saved = LOG_FILE, STATE_FILE
    LOG_FILE, STATE_FILE = "t_log.csv", "t_state.json"

    def check(name, cond):
        nonlocal ok
        print("[%s] %s" % ("PASS" if cond else "FAIL", name))
        ok = ok and cond

    def read(path):
        with open(path) as f:
            return f.read()

    try:
        check("valid: 10 in 3600, 1 in 10",
              valid(10, 3600) and valid(1, MIN_INTERVAL_S))
        check("invalid: 0 count, interval < min, too many",
              not valid(0, 100) and not valid(10, 99) and not valid(MAX_COUNT + 1, 10 ** 9))
        s = {"count": 10, "duration": 3600, "done": 0, "start": 1000000, "lead": LEAD_MS}
        check("due: first now, then every duration/count, last at (count-1) intervals",
              _due_ms(s, 0) == 1000000 and _due_ms(s, 1) == 1360000
              and _due_ms(s, 9) == 1000000 + 9 * 360000)
        s["start"] = now_ms()
        s["done"] = 1
        check("next delay = next due - lead", 0 < next_delay_ms(s) <= 360000 - s["lead"])
        clear()
        st = start(3, 60)
        check("start: header, state, first reading due now",
              read(LOG_FILE) == HEADER and load() is not None and st["done"] == 0
              and HEADER.split(",")[2] == "battery_V")
        more = record(st, 1796724000500, [20.0, 19.7, 1.1, 12.0, 34.0], (21.5, 40.5), 4.1234)
        check("record row with battery", more and read(LOG_FILE).endswith(
            "1,1796724001,4.123,20.0,12,34,19.7,21.5,40.5\n"))
        record(st, 1796724020000, None, None, None)
        check("record failed reading", read(LOG_FILE).endswith("2,1796724020,--,--,--,--,--,--,--\n"))
        more = record(st, 1796724040000, [1.0, 2.0, 3.0, 4.0, 5.0], (1.0, 2.0), 4.0)
        check("last reading ends the session", not more and load() is None)
    except Exception as e:
        print("[FAIL] error:", e)
        ok = False
    finally:
        for p in (LOG_FILE, STATE_FILE, STATE_FILE + ".tmp"):
            try:
                os.remove(p)
            except OSError:
                pass
        LOG_FILE, STATE_FILE = saved
    print("Datalog: %s" % ("PASS" if ok else "FAIL"))
    return ok

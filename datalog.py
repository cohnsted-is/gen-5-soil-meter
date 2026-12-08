"""Logging mode: the log file and the session state that survives deep sleep.

A session is {MOD,L,count,duration}: `count` readings spread evenly over
`duration` seconds, the first one at once, the last one `duration` seconds after
the start. Between readings the board sleeps; every wake-up the firmware reads,
appends one line to log.csv, and sleeps again until the next reading is due.

logstate.json exists only while a session is running. If the firmware boots
and finds it without a timer wake-up (power cycle or reset), the session was
interrupted. log.csv is kept; the next session overwrites it.

Reading n is due at start + n * duration / (count - 1), measured against the
RTC clock (ms resolution), so the readings do not drift by the time they take.
The sleep ends early (the "lead", self-adjusting) and the firmware waits out the
rest, so the reading starts on its due time; the log time is that start time.
"""
import json
import os
import time

STATE_FILE = "logstate.json"
LOG_FILE = "log.csv"
HEADER = "n,time,vwc,bulk_ec,pore_ec,soil_temp,air_temp,rh\n"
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
    return 2 <= count <= MAX_COUNT and duration >= (count - 1) * MIN_INTERVAL_S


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
    return s["start"] + n * s["duration"] * 1000 // (s["count"] - 1)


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


def record(s, stamp_ms, vals, air):
    """Append the reading (vals = TDR list or None, air = (temp, rh) or None)
    taken from stamp_ms (unix ms). Returns True while more readings are due."""
    n = s["done"]
    if vals:
        soil = "%.1f,%.0f,%.0f,%.1f" % (vals[0], vals[3], vals[4], vals[1])
    else:
        soil = "--,--,--,--"
    a = "%.1f,%.1f" % air if air else "--,--"
    with open(LOG_FILE, "a") as f:
        f.write("%d,%d,%s,%s\n" % (n + 1, (stamp_ms + 500) // 1000, soil, a))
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

"""Logging mode: the log file and the session state that survives deep sleep.

A session is {MOD,L,log_id,zone_id,count,duration}: `count` readings spread evenly over
`duration` seconds: the interval is duration / count, the first reading is taken at
once and the last one (count - 1) intervals later. Between readings the board sleeps; every wake-up the firmware reads,
appends one packet line to <log_id>.txt, and sleeps again until the next reading is due.

A packet (one line):
  {{A,board_id,firmware,0,0,yy:mm:dd:hh:mm:ss}{H,battery,air_temp,air_rh,0,0,0}{S,sensor_id,address,data}{U,log_id,zone_id,n}}
The S section is left out when the sensor does not answer its ID query; if it
answers but the measurement fails, data is "--". Failed values are "--".

logstate.json (session state incl. log_id and zone_id) exists only while a session
is running. If the firmware boots and finds it without a timer wake-up (power
cycle or reset), the session was interrupted. The log file is kept; log files are
never overwritten: a new session needs a new log_id (the mobile deletes old logs).

Reading n is due at start + n * duration / count, measured against the
RTC clock (ms resolution), so the readings do not drift by the time they take.
The sleep ends early (the "lead", self-adjusting) and the firmware waits out the
rest, so the reading starts on its due time; the log time is that start time.
"""
import binascii
import json
import machine
import os
import time
from version import FIRMWARE_VERSION

STATE_FILE = "logstate.json"
LOG_FILE = None             # set by start(): "<log_id>.txt"
MAX_ID_LEN = 32
BAD_ID_CHARS = ',{}/\\:*?"<>|'      # would break the packet framing or a FAT file name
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


def valid_id(s):
    """A log or zone id: 1..32 printable ASCII characters, none of , { } / \\ : * ? " < > |"""
    if not 1 <= len(s) <= MAX_ID_LEN or s[0] == " " or s[-1] == " ":
        return False
    for c in s:
        if not " " <= c <= "~" or c in BAD_ID_CHARS:
            return False
    return True


def log_file(log_id):
    return log_id + ".txt"


def log_exists(log_id):
    try:
        os.stat(log_file(log_id))
        return True
    except OSError:
        return False


def _save(state):
    with open(STATE_FILE + ".tmp", "w") as f:
        json.dump(state, f)
    os.rename(STATE_FILE + ".tmp", STATE_FILE)      # atomic


def load():
    """The running session's state dict, or None."""
    try:
        with open(STATE_FILE) as f:
            s = json.load(f)
        if s["done"] < s["count"] and s["log_id"] and s["zone_id"]:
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


def start(log_id, zone_id, count, duration):
    """Begin a session: empty <log_id>.txt, state saved. Returns the state.
    The first reading is due now."""
    global LOG_FILE
    LOG_FILE = log_file(log_id)
    with open(LOG_FILE, "w"):
        pass
    if DEBUG:
        with open("logdbg.csv", "w") as f:
            f.write("n,late_ms,lead_ms\n")
    s = {"log_id": log_id, "zone_id": zone_id, "count": count, "duration": duration,
         "done": 0, "start": now_ms(), "lead": LEAD_MS}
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


def packet(s, stamp_ms, sensor_id, sensor_addr, data, air, batt):
    """The packet line for reading s["done"] + 1.
    sensor_id = the sensor's I! answer or None (no sensor: S left out), data = its raw
    D0! answer (e.g. "0+12.3+4.5") or None (failed: "--"), air = (temp C, rh %) or None,
    batt = volts or None."""
    t = time.gmtime((stamp_ms + 500) // 1000 - _EPOCH_OFFSET)
    a = "{A,%s,%s,0,0,%02d:%02d:%02d:%02d:%02d:%02d}" % (
        binascii.hexlify(machine.unique_id()).decode().upper(), FIRMWARE_VERSION,
        t[0] % 100, t[1], t[2], t[3], t[4], t[5])
    h = "{H,%s,%s,%s,0,0,0}" % (
        "%.2f" % batt if batt else "--",
        "%.2f" % air[0] if air else "--", "%.2f" % air[1] if air else "--")
    sec = ""
    if sensor_id:
        sec = "{S,%s,%s,%s}" % (sensor_id, sensor_addr, data or "--")
    u = "{U,%s,%s,%d}" % (s["log_id"], s["zone_id"], s["done"] + 1)
    return "{" + a + h + sec + u + "}\n"


def record(s, stamp_ms, sensor_id, sensor_addr, data, air, batt=None):
    """Append the reading's packet (see packet()) taken from stamp_ms (unix ms).
    Returns True while more readings are due."""
    global LOG_FILE
    if LOG_FILE is None:                # new wake-up: the name comes from the saved state
        LOG_FILE = log_file(s["log_id"])
    with open(LOG_FILE, "a") as f:
        f.write(packet(s, stamp_ms, sensor_id, sensor_addr, data, air, batt))
    s["done"] += 1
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
    STATE_FILE = "t_state.json"
    tfile = "t-log#1.txt"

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
        check("ids: letters, digits, specials ok; comma, braces, slash, empty, long bad",
              valid_id("Z-1_a#b@3 x") and valid_id("a" * 32) and not valid_id("a,b")
              and not valid_id("a{b") and not valid_id("a}b") and not valid_id("a/b")
              and not valid_id("") and not valid_id("a" * 33) and not valid_id("a\nb"))
        s = {"count": 10, "duration": 3600, "done": 0, "start": 1000000, "lead": LEAD_MS}
        check("due: first now, then every duration/count, last at (count-1) intervals",
              _due_ms(s, 0) == 1000000 and _due_ms(s, 1) == 1360000
              and _due_ms(s, 9) == 1000000 + 9 * 360000)
        s["start"] = now_ms()
        s["done"] = 1
        check("next delay = next due - lead", 0 < next_delay_ms(s) <= 360000 - s["lead"])
        clear()
        clear()
        st = start("t-log#1", "Zone 7", 3, 60)
        check("start: empty <log_id>.txt, state with ids, first reading due now",
              LOG_FILE == tfile and read(tfile) == "" and st["done"] == 0
              and load()["log_id"] == "t-log#1" and load()["zone_id"] == "Zone 7"
              and log_exists("t-log#1") and not log_exists("t-log#2"))
        sid, raw = "014AcclimaTR315H2.690070752", "0+20.0+19.7+1.1+12.0+34.0"
        board = binascii.hexlify(machine.unique_id()).decode().upper()
        pre = "{{A,%s,%s,0,0,26:12:08:10:00:01}" % (board, FIRMWARE_VERSION)
        more = record(st, 1796724000500, sid, "0", raw, (21.5, 40.5), 4.1234)
        check("packet A H S U", more and read(tfile) == pre
              + "{H,4.12,21.50,40.50,0,0,0}{S,%s,0,%s}{U,t-log#1,Zone 7,1}}\n" % (sid, raw))
        record(st, 1796724020000, sid, "0", None, None, None)
        check("sensor present, data failed; air and battery failed",
              read(tfile).endswith("{H,--,--,--,0,0,0}{S,%s,0,--}{U,t-log#1,Zone 7,2}}\n" % sid))
        more = record(st, 1796724040000, None, "0", None, (1.0, 2.0), 4.0)
        check("no sensor: S left out; last reading ends the session",
              not more and load() is None and read(tfile).endswith(
                  "{H,4.00,1.00,2.00,0,0,0}{U,t-log#1,Zone 7,3}}\n"))
    except Exception as e:
        print("[FAIL] error:", e)
        ok = False
    finally:
        for p in (tfile, STATE_FILE, STATE_FILE + ".tmp"):
            try:
                os.remove(p)
            except OSError:
                pass
        LOG_FILE, STATE_FILE = saved
    print("Datalog: %s" % ("PASS" if ok else "FAIL"))
    return ok

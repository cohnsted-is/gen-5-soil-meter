"""User settings, kept across power cycles.

The defaults live here in code. Only settings that differ from the default
are stored, in settings.json on the flash file system, so a firmware update
that changes a default reaches every setting the user never touched.

    import settings
    settings.load()                  # once at boot
    settings.get("temp_units")       # -> "C"
    settings.set("temp_units", "F")   # validated, saved only if it changed
    settings.reset()                 # back to defaults (deletes the file)

Saves are power-loss safe: the new file is written under another name and
then renamed over the old one. A missing, corrupt or invalid file is ignored
and the defaults are used.
"""
import json
import os

FILE = "settings.json"
_TMP = "settings.tmp"
VERSION = 1             # stored in the file, for migrating old files later

# name: default value
DEFAULTS = {
    "temp_units": "C",
    "ec_units": "uS/cm",
    "language": "english",
    "ble_name": "Earth Scout",  # while this default, the chip serial is appended
}

# name: allowed values (settings not listed here are not restricted this way)
CHOICES = {
    "temp_units": ("C", "F"),
    "ec_units": ("uS/cm", "dS/m"),
    "language": ("english",),
}

# name: max length in bytes (the BLE advertising packet has room for 26)
MAX_LEN = {
    "ble_name": 20,
}

_overrides = {}         # settings that differ from DEFAULTS


def _valid(key, value):
    """True if key is a known setting and value is acceptable for it."""
    if key not in DEFAULTS:
        return False
    if type(value) is not type(DEFAULTS[key]):
        return False
    if key in CHOICES and value not in CHOICES[key]:
        return False
    if isinstance(value, str):
        n = len(value.encode())
        if n == 0 or n > MAX_LEN.get(key, 64):
            return False
    return True


def load():
    """Read the stored settings. Returns True if a valid file was read."""
    _overrides.clear()
    try:
        with open(FILE) as f:
            data = json.load(f)
        stored = data["settings"]
    except (OSError, ValueError, KeyError, TypeError):
        return False        # none yet, or damaged: run on the defaults
    for key, value in stored.items():
        if _valid(key, value) and value != DEFAULTS[key]:
            _overrides[key] = value     # unknown or bad entries are dropped
    return True


def get(key):
    if key not in DEFAULTS:
        raise KeyError(key)
    return _overrides.get(key, DEFAULTS[key])


def snapshot():
    """All current settings as a new dict."""
    out = dict(DEFAULTS)
    out.update(_overrides)
    return out


def match(key, text):
    """The allowed value of a choice setting that equals text ignoring case
    (so "f" -> "F", "ds/m" -> "dS/m"), or None."""
    text = text.lower()
    for choice in CHOICES.get(key, ()):
        if choice.lower() == text:
            return choice
    return None


def set_many(changes):
    """Change several settings at once, all or nothing, with a single save.
    changes is a dict. Returns False (nothing changed) if any key or value is
    not valid. The file is only written when something really changes."""
    for key, value in changes.items():
        if not _valid(key, value):
            return False
    changed = False
    for key, value in changes.items():
        if get(key) == value:
            continue
        changed = True
        if value == DEFAULTS[key]:
            del _overrides[key]
        else:
            _overrides[key] = value
    if changed:
        save()
    return True


def set(key, value):
    """Change one setting (see set_many)."""
    return set_many({key: value})


def save():
    """Write the overrides; with none left the file is removed."""
    if not _overrides:
        _remove(FILE)
        return
    with open(_TMP, "w") as f:
        json.dump({"version": VERSION, "settings": _overrides}, f)
    try:
        os.rename(_TMP, FILE)       # replaces the old file in one step
    except OSError:
        _remove(FILE)               # file systems that refuse to overwrite
        os.rename(_TMP, FILE)


def reset():
    """Back to the factory defaults."""
    _overrides.clear()
    _remove(FILE)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def test():
    """Round trip through the file system; leaves the user's settings as found."""
    ok = True
    saved = dict(_overrides)

    def check(name, cond):
        nonlocal ok
        print("[%s] %s" % ("PASS" if cond else "FAIL", name))
        ok = ok and cond

    try:
        reset()
        check("defaults after reset", snapshot() == DEFAULTS)
        check("no file when on defaults", FILE not in os.listdir())
        check("set valid", set("temp_units", "F") and get("temp_units") == "F")
        check("rejects bad choice", not set("temp_units", "K"))
        check("rejects wrong type", not set("temp_units", 5))
        check("rejects unknown key", not set("nope", "x"))
        check("set_many all or nothing", not set_many({"ec_units": "dS/m", "temp_units": "K"})
              and get("ec_units") == "uS/cm" and set_many({"ec_units": "dS/m", "temp_units": "F"}))
        check("match ignores case", match("ec_units", "ds/m") == "dS/m" and match("temp_units", "x") is None)
        check("rejects empty / too long name",
              not set("ble_name", "") and not set("ble_name", "x" * 21))
        check("custom name", set("ble_name", "Field 7"))
        check("no temp file left", _TMP not in os.listdir())
        _overrides.clear()                  # simulate a power cycle
        check("loads from file", load() and get("temp_units") == "F"
              and get("ble_name") == "Field 7")
        set("temp_units", "C")              # back to default -> entry dropped
        with open(FILE) as f:
            check("default value not stored", "temp_units" not in json.load(f)["settings"])
        with open(FILE, "w") as f:
            f.write('{"version": 1, "settings": {"temp_units": "bogus", "x": 1}}')
        check("ignores invalid entries", load() and snapshot() == DEFAULTS)
        with open(FILE, "w") as f:
            f.write("{not json")
        check("survives a corrupt file", not load() and snapshot() == DEFAULTS)
    except Exception as e:
        print("[FAIL] error:", e)
        ok = False
    finally:
        _overrides.clear()
        _overrides.update(saved)
        save()
    print("Settings: %s" % ("PASS" if ok else "FAIL"))
    return ok

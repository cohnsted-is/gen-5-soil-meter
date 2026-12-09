r"""Board hardware self-test.

Runs each component test in isolation. One failure does not stop the others.

Run:  tools/deploy.sh --run selftest.py   (Windows: tools\deploy.ps1 -Run selftest.py)
or from the REPL:  import selftest; selftest.run_all()
"""
import sys
from machine import Pin, I2C

import pinmap


def setup_i2c():
    return I2C(pinmap.I2C_ID, scl=Pin(pinmap.I2C_SCL),
               sda=Pin(pinmap.I2C_SDA), freq=pinmap.I2C_FREQ)


# ---------- Individual tests ----------

def test_sht40():
    from drivers import sht40
    return sht40.test(setup_i2c(), pinmap.SHT40_ADDR)


def test_backlight():
    # Tests both the main and backup backlights
    from drivers import backlight
    return backlight.test()


def test_display():
    from drivers import sharp_lcd
    return sharp_lcd.test()


def test_oled():
    from drivers import ssd1306
    return ssd1306.test(setup_i2c(), pinmap.OLED_ADDR)


def test_keypad():
    from drivers import keypad
    return keypad.test()


def test_sdi12():
    from drivers import sdi12
    return sdi12.test()


def test_ble():
    from drivers import ble
    return ble.test()


def test_settings():
    import settings
    return settings.test()


def test_datalog():
    import datalog
    return datalog.test()


def test_battery():
    from drivers import battery
    return battery.test()


# ---------- Runner ----------

TESTS = [
    ("SHT40", test_sht40),
    ("Backlight", test_backlight),
    ("Keypad", test_keypad),
    ("OLED", test_oled),
    ("Display", test_display),
    ("SDI-12", test_sdi12),
    ("Battery", test_battery),
    ("BLE", test_ble),
    ("Settings", test_settings),
    ("Datalog", test_datalog),
]


def run_all(names=None):
    """Run all tests, or only those whose name is in `names`."""
    results = []
    for name, fn in TESTS:
        if names and name not in names:
            continue
        print("\n=== {} ===".format(name))
        try:
            ok = bool(fn())
        except Exception as e:
            print("Exception:")
            sys.print_exception(e)
            ok = False
        print("[PASS]" if ok else "[FAIL]", name)
        results.append((name, ok))

    print("\n===== SUMMARY =====")
    for name, ok in results:
        print("{:<12} {}".format(name, "PASS" if ok else "FAIL"))
    return all(ok for _, ok in results)


if __name__ == "__main__":
    print("Starting hardware self-test...")
    run_all()

"""Board hardware self-test.

Runs each component test in isolation. One failure does not stop the others.
"""
import sys
import time
from machine import Pin, I2C, SPI, SoftI2C

import pinmap


# ---------- Setup helpers (one per component) ----------

def setup_i2c():
    return I2C(pinmap.I2C_ID, scl=Pin(pinmap.I2C_SCL),
               sda=Pin(pinmap.I2C_SDA), freq=pinmap.I2C_FREQ)


def setup_lcd():
    # TODO: create SPI (baudrate ~1-2 MHz, firstbit LSB if supported), return SharpLCD
    pass


def setup_backlight():
    from drivers.backlight import Backlight
    return Backlight(pinmap.BACKLIGHT, pinmap.BACKLIGHT_PWM_FREQ)


def setup_keypad():
    from drivers.keypad import Keypad
    return Keypad()


def setup_sdi12():
    # TODO: return SDI12(...) from pinmap
    pass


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


def test_keypad():
    from drivers import keypad
    return keypad.test()


def test_sdi12():
    pass


# ---------- Runner ----------

TESTS = [
    ("SHT40", test_sht40),
    ("Backlight", test_backlight),
    ("Keypad", test_keypad),
    ("Display", test_display),
    # SDI-12 test to be added later:
    # ("SDI-12", test_sdi12),
]


def run_all():
    results = []
    for name, fn in TESTS:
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


# TODO: optional menu to run a single test by name from the REPL
time.sleep_ms(5000)
print("Starting hardware self-test...")
run_all()

# print("Testing backlights manually...")
# time.sleep_ms(2000)
# Pin(pinmap.BACKLIGHT, Pin.OUT).value(1)
# time.sleep_ms(2000)
# Pin(pinmap.BACKUP_BACKLIGHT, Pin.OUT).value(0)
# time.sleep_ms(2000)
print("Hardware self-test again.")
run_all()

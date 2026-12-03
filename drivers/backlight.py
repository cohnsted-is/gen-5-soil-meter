"""LED backlight control (PWM)."""
import time
from machine import Pin, PWM

import pinmap


class Backlight:
    def __init__(self, pin, freq=1000):
        self._pwm = PWM(Pin(pin, Pin.OUT), freq=freq, duty_u16=0)

    def on(self):
        self._pwm.duty_u16(65535)

    def off(self):
        self._pwm.duty_u16(0)

    def set(self, percent):
        if percent < 0:
            percent = 0
        elif percent > 100:
            percent = 100
        self._pwm.duty_u16(percent * 65535 // 100)

    def deinit(self):
        self._pwm.deinit()


def _test_one(name, pin, freq):
    ok = True
    bl = None
    try:
        bl = Backlight(pin, freq)
        print("Testing %s on GPIO%d" % (name, pin))
        for _ in range(3):
            bl.on()
            time.sleep_ms(1000)
            bl.off()
            time.sleep_ms(1000)
        for p in range(0, 101, 5):
            bl.set(p)
            time.sleep_ms(100)
        for p in range(100, -1, -5):
            bl.set(p)
            time.sleep_ms(100)
        bl.off()
    except Exception as e:
        print("error:", e)
        ok = False
    finally:
        if bl:
            bl.deinit()
    print("[%s] backlight %s" % ("PASS" if ok else "FAIL", name))
    return ok


def test(pin=None, freq=None):
    """Blink x3 then ramp 0->100->0 on the main and backup backlights.

    Needs visual confirmation (watch the LEDs).
    If pin is given, only that pin is tested. freq defaults to
    pinmap.BACKLIGHT_PWM_FREQ.
    """
    if freq is None:
        freq = pinmap.BACKLIGHT_PWM_FREQ
    if pin is not None:
        targets = (("custom", pin),)
    else:
        targets = (("main", pinmap.BACKLIGHT),
                   ("backup", pinmap.BACKUP_BACKLIGHT))
    results = [_test_one(n, p, freq) for n, p in targets if p is not None]
    passed = len(results) > 0 and all(results)
    print("Backlight: %d/%d passed" % (sum(results), len(results)))
    return passed

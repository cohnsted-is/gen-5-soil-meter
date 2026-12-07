"""Keypad driver: individual buttons, with debounce."""
import time
from machine import Pin


import pinmap

UP = "UP"
SELECT = "SELECT"
DOWN = "DOWN"
BACKLIGHT = "BACKLIGHT"
KEYS = (UP, SELECT, DOWN, BACKLIGHT)


class Keypad:
    """4 individual buttons plus one status LED.

    active_low=True: button pulls the pin to GND when pressed (internal pull-up).
    """

    def __init__(self, active_low=True, debounce_ms=30):
        self._active_low = active_low
        self._debounce_ms = debounce_ms
        pull = Pin.PULL_UP if active_low else Pin.PULL_DOWN
        pins = (pinmap.KEYPAD_UP, pinmap.KEYPAD_SELECT,
                pinmap.KEYPAD_DOWN, pinmap.KEYPAD_BACKLIGHT)
        self._pins = tuple(Pin(p, Pin.IN, pull) for p in pins)
        self._led = Pin(pinmap.KEYPAD_LED, Pin.OUT, value=0)
        # Debounced state and per-key timestamp of last raw change
        self._state = [False] * 4
        self._raw = [False] * 4
        self._changed = [0] * 4

    def _read_raw(self, i):
        v = self._pins[i].value()
        return (not v) if self._active_low else bool(v)

    def update(self):
        """Poll and debounce all keys. Returns list of keys newly pressed."""
        now = time.ticks_ms()
        pressed = []
        for i in range(4):
            raw = self._read_raw(i)
            if raw != self._raw[i]:
                self._raw[i] = raw
                self._changed[i] = now
            elif (raw != self._state[i] and
                  time.ticks_diff(now, self._changed[i]) >= self._debounce_ms):
                self._state[i] = raw
                if raw:
                    pressed.append(KEYS[i])
        return pressed

    def is_pressed(self, key):
        """Debounced state of a key (call update() regularly)."""
        return self._state[KEYS.index(key)]

    def get_key(self):
        """Return the first newly pressed key, or None."""
        pressed = self.update()
        return pressed[0] if pressed else None

    def wait_release(self, timeout_ms=2000):
        """Block until no key is pressed (or the timeout), ignoring the presses.
        For a key still held down when the firmware starts, e.g. the wake-up key."""
        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            self.update()
            if not any(self._state) and not any(self._raw):
                return
            time.sleep_ms(10)

    def led_on(self):
        self._led.value(1)

    def led_off(self):
        self._led.value(0)

    def led_toggle(self):
        self._led.value(not self._led.value())

    def deinit(self):
        self._led.value(0)


def test(keypad=None, duration_s=15):
    """Blink the LED, then print key presses for duration_s.

    Passes if all 4 keys are seen (LED needs visual confirmation).
    """
    kp = keypad or Keypad()
    try:
        for _ in range(3):
            kp.led_on()
            time.sleep_ms(200)
            kp.led_off()
            time.sleep_ms(200)
        print("[PASS] LED blinked 3x (confirm visually)")
        print("Press all keys within %d s: %s" % (duration_s, ", ".join(KEYS)))
        seen = set()
        end = time.ticks_add(time.ticks_ms(), duration_s * 1000)
        while time.ticks_diff(end, time.ticks_ms()) > 0:
            for key in kp.update():
                print("pressed:", key)
                seen.add(key)
                kp.led_toggle()
            time.sleep_ms(5)
        kp.led_off()
        for key in KEYS:
            print("[%s] key %s" % ("PASS" if key in seen else "FAIL", key))
        ok = len(seen) == len(KEYS)
        print("Keypad: %d/%d keys seen" % (len(seen), len(KEYS)))
        return ok
    finally:
        if keypad is None:
            kp.deinit()

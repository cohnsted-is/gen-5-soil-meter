"""Deep sleep with keypad wake-up.

Deep sleep stops the CPU and RAM and drops USB and BLE; waking restarts the
firmware from the beginning. Any keypad key wakes the board.

Output pins keep their level through sleep (pin hold) so the sensor's 12 V
supply stays off and the SDI-12 driver stays in receive. The holds survive the
wake-up restart, so release_holds() runs first thing at boot.
"""
import esp32
import time
import machine
from machine import Pin

import pinmap

# Outputs whose level is held during deep sleep: (pin, level)
_HELD = (
    (pinmap.NEN_12V, 1),                    # active low: 1 = sensor supply off
    (pinmap.SDI12_DIR, 1 - pinmap.SDI12_DIR_TX_LEVEL),    # receive
    (pinmap.KEYPAD_LED, 0),
)
_KEYS = (pinmap.KEYPAD_UP, pinmap.KEYPAD_SELECT,
         pinmap.KEYPAD_DOWN, pinmap.KEYPAD_BACKLIGHT)


def woke_from_deep_sleep():
    return machine.reset_cause() == machine.DEEPSLEEP_RESET


def release_holds():
    """Un-hold the pins at the level they were held at (no glitch)."""
    for pin, level in _HELD:
        if pin is not None:
            Pin(pin, Pin.OUT, value=level, hold=False)
    for pin in _KEYS:
        Pin(pin, Pin.IN, Pin.PULL_UP, hold=False)


def woke_from_timer():
    """True after a timer wake-up (logging mode readings)."""
    return woke_from_deep_sleep() and machine.wake_reason() == machine.TIMER_WAKE


def woke_from_key():
    """True after a keypad wake-up."""
    return woke_from_deep_sleep() and machine.wake_reason() == machine.EXT1_WAKE


def wait_keys_released(timeout_ms=2000):
    """Block until no key is down (a held key would wake the board again at once)."""
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < timeout_ms:
        if all(Pin(p, Pin.IN, Pin.PULL_UP).value() for p in _KEYS):
            return
        time.sleep_ms(10)


def deep_sleep(timer_ms=None):
    """Hold the pins and sleep. Does not return. Any key wakes the board; with
    timer_ms the timer wakes it too (logging mode readings)."""
    for pin, level in _HELD:
        if pin is not None:
            Pin(pin, Pin.OUT, value=level, hold=True)
    # keys are active low with pull-ups (held so they stay up during sleep)
    keys = [Pin(pin, Pin.IN, Pin.PULL_UP, hold=True) for pin in _KEYS]
    esp32.wake_on_ext1(keys, esp32.WAKEUP_ALL_LOW)      # one key low is enough
    if timer_ms is None:
        machine.deepsleep()
    else:
        machine.deepsleep(int(timer_ms))

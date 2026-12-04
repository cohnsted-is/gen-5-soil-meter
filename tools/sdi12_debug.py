"""SDI-12 line probe. Tries every polarity / direction-pin combination and
prints the raw bytes heard after '?!' and '0I!'.

Run: tools\\deploy.ps1 -NoDeploy -Run tools\\sdi12_debug.py
"""
import time
from machine import Pin

import pinmap
from drivers.sdi12 import SDI12

for name, p in (("RX", pinmap.SDI12_RX), ("TX", pinmap.SDI12_TX),
                ("DIR", pinmap.SDI12_DIR), ("NEN_12V", pinmap.NEN_12V)):
    print("idle level GPIO%d (%s): %d" % (p, name, Pin(p, Pin.IN).value()))

sdi = SDI12(pinmap.SDI12_UART_ID, pinmap.SDI12_TX, pinmap.SDI12_RX,
            pinmap.SDI12_DIR, False, pinmap.NEN_12V)
sdi.power_on(1500)
sdi.deinit()
# deinit() cut power; the loop below powers it again per combination


def probe(sdi, cmd):
    sdi._send_break()
    sdi._uart.write(cmd)
    sdi._uart.flush()
    sdi._rx_mode()
    echo = b""
    t0 = time.ticks_ms()
    got = b""
    while time.ticks_diff(time.ticks_ms(), t0) < 400:
        n = sdi._uart.any()
        if n:
            got += sdi._uart.read(n)
        time.sleep_ms(2)
    return got


for inverted in (False, True):
    for tx_level in (1, 0):
        sdi = SDI12(pinmap.SDI12_UART_ID, pinmap.SDI12_TX, pinmap.SDI12_RX,
                    pinmap.SDI12_DIR, inverted, pinmap.NEN_12V, tx_level)
        sdi.power_on(1500)
        print("\n== inverted=%s dir_tx_level=%d" % (inverted, tx_level))
        for cmd in ("?!", "0I!", "?!"):
            print(" %-4s -> %r" % (cmd, probe(sdi, cmd)))
        sdi.deinit()
print("\ndone")

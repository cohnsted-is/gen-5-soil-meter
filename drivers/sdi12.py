"""SDI-12 master driver over UART (1200 baud, 7E1, half-duplex, single data line).

Protocol notes:
- Break: line spacing >= 12 ms, then marking >= 8.33 ms, before each command
- Commands: <addr><cmd>!  e.g. "?!", "0I!", "0C!", "0D0!"
- Response terminates with <CR><LF>; sensor answers within 15 ms
- C! (concurrent): answer is atttnn = address, ttt seconds until data is ready,
  nn values. No service request is sent, so the master waits ttt seconds.
- M! (measure): answer is atttn. The sensor sends a service request (a<CR><LF>)
  when ready, so the wait can end early.
- D0!..D9! return the values as +/- prefixed numbers, e.g. "0+12.3-4.5"

Line polarity: the SDI-12 line idles low (marking), the opposite of a normal
UART. `inverted=True` means the board hardware already inverts the line, so the
MCU pin sees ordinary UART levels. `inverted=False` means the pin is wired
straight to the SDI-12 line, so the UART inverts TX/RX itself.

Blocking: every command takes at least the 21 ms break plus the transfer time.
Waiting for a measurement blocks for the sensor-reported ttt (up to 999 s),
sleeping in 10 ms slices. power_on() blocks wait_ms for the sensor start-up.
"""
import time
from machine import UART, Pin

_BREAK_SPACE_MS = 25    # spec: >= 12 ms (25 ms is what the previous board used)
_BREAK_MARK_MS = 25     # spec: >= 8.33 ms
_FIRST_BYTE_MS = 100    # spec: 15 ms, with margin for the half-duplex switch
_RESPONSE_MS = 1500     # whole response, longest is ~81 chars * 8.33 ms
_BUF_SIZE = 100         # one response line (spec max is 81 chars + CRLF)


def _parse_values(s, start=1):
    """Parse '+1.5-2.25+3' (from index start) into [1.5, -2.25, 3.0].

    Raises ValueError on malformed input.
    """
    vals = []
    n = len(s)
    i = start
    while i < n:
        if s[i] != "+" and s[i] != "-":
            raise ValueError("bad value")
        j = i + 1
        while j < n and s[j] != "+" and s[j] != "-":
            j += 1
        vals.append(float(s[i:j]))
        i = j
    return vals


class SDI12:
    def __init__(self, uart_id, tx, rx, dir_pin=None, inverted=False,
                 nen_12v=None, dir_tx_level=1):
        """dir_tx_level: level on dir_pin that enables the transmitter.

        nen_12v is the active-LOW enable of the sensor supply (None if the
        sensor is always powered). The supply starts off.
        """
        self._uart_id = uart_id
        self._tx = tx
        self._rx = rx
        self._uart_invert = not inverted
        self._dir_tx_level = 1 if dir_tx_level else 0
        self._dir = None
        if dir_pin is not None:
            self._dir = Pin(dir_pin, Pin.OUT, value=1 - self._dir_tx_level)
        self._nen = None
        if nen_12v is not None:
            self._nen = Pin(nen_12v, Pin.OUT, value=1)    # 1 = supply off
        self._buf = bytearray(_BUF_SIZE)
        self._mv = memoryview(self._buf)
        self._uart = None
        self.raw_data = None    # the D0!.. answer(s) of the last read_measurement, e.g. "0+12.3-4.5"
        self._open_uart()

    # ---- hardware ----

    def _open_uart(self):
        inv = (UART.INV_TX | UART.INV_RX) if self._uart_invert else 0
        self._uart = UART(self._uart_id, baudrate=1200, bits=7, parity=0,
                          stop=1, tx=self._tx, rx=self._rx, invert=inv,
                          timeout=0)

    def _tx_mode(self):
        if self._dir is not None:
            self._dir.value(self._dir_tx_level)

    def _rx_mode(self):
        if self._dir is not None:
            self._dir.value(1 - self._dir_tx_level)

    def power_on(self, wait_ms=1000):
        """Enable the sensor supply and wait for start-up (spec: up to 1 s)."""
        if self._nen is not None:
            self._nen.value(0)
        time.sleep_ms(wait_ms)

    def power_off(self):
        if self._nen is not None:
            self._nen.value(1)

    def deinit(self):
        self.power_off()
        self._rx_mode()
        if self._uart is not None:
            self._uart.deinit()
            self._uart = None

    def _send_break(self):
        """Hold the line in spacing >= 12 ms, then marking >= 8.33 ms.

        The UART cannot do this length of break, so the TX pin is taken over as
        a GPIO for the break and handed back to the UART afterwards.
        """
        self._uart.deinit()
        # UART idle (marking) level on the pin is high, or low if inverted
        space = 1 if self._uart_invert else 0
        self._tx_mode()
        pin = Pin(self._tx, Pin.OUT, value=space)
        time.sleep_ms(_BREAK_SPACE_MS)
        pin.value(1 - space)
        time.sleep_ms(_BREAK_MARK_MS)
        self._open_uart()

    def _read_line(self, first_ms=_FIRST_BYTE_MS, total_ms=_RESPONSE_MS):
        """Read up to LF. Returns the line without CR/LF, or None on timeout."""
        u = self._uart
        buf = self._buf
        mv = self._mv
        n = 0
        t0 = time.ticks_ms()
        while True:
            limit = total_ms if n else first_ms
            if time.ticks_diff(time.ticks_ms(), t0) > limit:
                return None
            k = u.any()
            if k:
                if n + k > _BUF_SIZE:
                    k = _BUF_SIZE - n
                    if k <= 0:
                        return None     # line too long, give up
                got = u.readinto(mv[n:n + k], k)
                if got:
                    n += got
                    if buf[n - 1] == 10:
                        break
            else:
                time.sleep_ms(1)
        return bytes(mv[:n]).decode().rstrip("\r\n")

    # ---- protocol ----

    def command(self, cmd, retries=3):
        """Send command (e.g. '0I!') and return the response string or None.

        On no answer the break + command is repeated, up to `retries` times
        (the spec asks for at least 3 attempts).
        """
        for _ in range(retries):
            self._send_break()
            self._uart.write(cmd)
            self._uart.flush()
            self._rx_mode()
            while self._uart.any():     # discard our own echo, if any
                self._uart.read()
            line = self._read_line()
            if line is not None:
                # this circuit echoes our own command on RX; drop a late echo
                if line.startswith(cmd):
                    line = line[len(cmd):]
                return line
        return None

    def address_query(self):
        """'?!' -> the sensor's address character, or None.

        Only valid with a single sensor on the bus.
        """
        r = self.command("?!")
        if r is not None and len(r) == 1:
            return r
        return None

    def identify_raw(self, addr="0"):
        """'aI!' -> the sensor's full answer, e.g. '014AcclimaTR315H2.690070752', or None."""
        r = self.command(addr + "I!")
        if r is None or len(r) < 20 or r[0] != addr:
            return None
        return r

    def identify(self, addr="0"):
        """'aI!' -> dict(sdi_version, vendor, model, version, extra) or None."""
        r = self.identify_raw(addr)
        if r is None:
            return None
        return {
            "sdi_version": r[1:3],
            "vendor": r[3:11].strip(),
            "model": r[11:17].strip(),
            "version": r[17:20],
            "extra": r[20:],
        }

    def start_measurement(self, addr="0", concurrent=True):
        """'aC!' (or 'aM!') -> (seconds until ready, number of values) or None."""
        r = self.command(addr + ("C!" if concurrent else "M!"))
        if r is None or r[0] != addr:
            return None
        try:
            return int(r[1:4]), int(r[4:])
        except ValueError:
            return None

    def read_data(self, addr="0", index=0):
        """'aD<index>!' -> list of floats, or None."""
        r = self.command(addr + "D" + str(index) + "!")
        if r is None or r[0] != addr:
            return None
        self.raw_data = r if index == 0 else self.raw_data + r[1:]
        try:
            return _parse_values(r)
        except ValueError:
            return None

    def _wait(self, seconds, service_addr=None):
        """Wait for a measurement; with service_addr, end early on 'a<CR><LF>'."""
        end = time.ticks_add(time.ticks_ms(), int(seconds * 1000))
        while time.ticks_diff(end, time.ticks_ms()) > 0:
            if service_addr is not None and self._uart.any():
                if self._read_line(50, 100) == service_addr:
                    return
            time.sleep_ms(10)

    def read_measurement(self, addr="0", concurrent=True):
        """Start a measurement, wait, and read all values. Returns list or None.

        Blocks for the sensor-reported measurement time.
        """
        self.raw_data = None
        r = self.start_measurement(addr, concurrent)
        if r is None:
            return None
        wait_s, count = r
        self._wait(wait_s, None if concurrent else addr)
        vals = []
        for index in range(10):         # D0..D9
            if len(vals) >= count:
                break
            part = self.read_data(addr, index)
            if part is None:
                return None
            if not part:
                break
            vals.extend(part)
        if len(vals) < count:
            return None
        return vals[:count]


def test(sdi=None):
    """Query address, identify (I!), then measure (C!) and read data (D0!).

    Passes if the sensor identifies itself and returns the promised values.
    If sdi is None, one is built from pinmap, the sensor is powered for the
    test and switched off afterwards.
    """
    own = sdi is None
    ok = False
    try:
        if own:
            import pinmap
            sdi = SDI12(pinmap.SDI12_UART_ID, pinmap.SDI12_TX, pinmap.SDI12_RX,
                        pinmap.SDI12_DIR, pinmap.SDI12_INVERTED, pinmap.NEN_12V,
                        pinmap.SDI12_DIR_TX_LEVEL)
            sdi.power_on()

        addr = sdi.address_query()
        print("[%s] address query: %r" % ("PASS" if addr else "FAIL", addr))
        addr = addr or "0"

        info = sdi.identify(addr)
        print("[%s] identify: %s" % ("PASS" if info else "FAIL", info))

        t0 = time.ticks_ms()
        vals = sdi.read_measurement(addr)
        dt = time.ticks_diff(time.ticks_ms(), t0)
        print("[%s] measurement (%d ms): %s" %
              ("PASS" if vals else "FAIL", dt, vals))

        ok = bool(info) and bool(vals)
    except Exception as e:
        print("[FAIL] error:", e)
        ok = False
    finally:
        if own and sdi is not None:
            sdi.deinit()
    print("SDI-12: %s" % ("PASS" if ok else "FAIL"))
    return ok

"""SHT40 temperature/humidity sensor driver (I2C)."""
import time

CMD_MEASURE_HIGH = 0xFD    # high precision, ~8.2 ms
CMD_MEASURE_MED = 0xF6
CMD_MEASURE_LOW = 0xE0
CMD_SERIAL = 0x89
CMD_RESET = 0x94


_CMDS = {
    "high": (CMD_MEASURE_HIGH, 10),   # command, wait ms (max 8.3)
    "med": (CMD_MEASURE_MED, 5),      # max 4.5
    "low": (CMD_MEASURE_LOW, 2),      # max 1.6
}


class SHT40:
    def __init__(self, i2c, addr=0x44):
        self._i2c = i2c
        self._addr = addr
        self._cmd = bytearray(1)
        self._buf = bytearray(6)

    @staticmethod
    def _crc8(data):
        crc = 0xFF
        for b in data:
            crc ^= b
            for _ in range(8):
                crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
        return crc

    def _transfer(self, cmd, wait_ms):
        self._cmd[0] = cmd
        self._i2c.writeto(self._addr, self._cmd)
        time.sleep_ms(wait_ms)
        self._i2c.readfrom_into(self._addr, self._buf)
        b = self._buf
        if self._crc8(b[0:2]) != b[2] or self._crc8(b[3:5]) != b[5]:
            raise OSError("SHT40 CRC error")
        return (b[0] << 8) | b[1], (b[3] << 8) | b[4]

    def reset(self):
        self._cmd[0] = CMD_RESET
        self._i2c.writeto(self._addr, self._cmd)
        time.sleep_ms(2)  # max 1 ms soft reset time

    def serial_number(self):
        hi, lo = self._transfer(CMD_SERIAL, 1)
        return (hi << 16) | lo

    def read(self, precision="high"):
        """Return (temp_c, rh_percent)."""
        cmd, wait = _CMDS[precision]
        t_raw, rh_raw = self._transfer(cmd, wait)
        temp = -45 + 175 * t_raw / 65535
        rh = -6 + 125 * rh_raw / 65535
        rh = 0.0 if rh < 0 else (100.0 if rh > 100 else rh)
        return temp, rh


def test(i2c=None, addr=None):
    """Scan bus, check address, read serial number and one measurement."""
    ok = True
    try:
        if i2c is None:
            from machine import I2C, Pin
            import pinmap
            i2c = I2C(pinmap.I2C_ID, sda=Pin(pinmap.I2C_SDA),
                      scl=Pin(pinmap.I2C_SCL), freq=pinmap.I2C_FREQ)
        if addr is None:
            import pinmap
            addr = pinmap.SHT40_ADDR

        found = i2c.scan()
        present = addr in found
        print("[%s] SHT40 at 0x%02X (bus: %s)" %
              ("PASS" if present else "FAIL", addr, [hex(a) for a in found]))
        if not present:
            return False

        s = SHT40(i2c, addr)
        s.reset()
        sn = s.serial_number()
        print("[PASS] serial number 0x%08X" % sn)

        t, rh = s.read()
        plausible = -40 <= t <= 125 and 0 <= rh <= 100
        print("[%s] temp %.2f C, RH %.1f %%" % ("PASS" if plausible else "FAIL", t, rh))
        ok = plausible
    except Exception as e:
        print("[FAIL] error:", e)
        ok = False
    print("SHT40: %s" % ("PASS" if ok else "FAIL"))
    return ok

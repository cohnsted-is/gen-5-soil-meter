"""Sharp LS027B7DH01 memory LCD driver (400x240, 1-bit).

Notes:
- SPI, LSB first, CS is active HIGH (drive CS manually as a GPIO)
- Must toggle VCOM periodically (EXTCOMIN pin or M1 command bit)
- Line address is 1-based, data is 400 bits = 50 bytes per line
- Framebuffer: 400*240/8 = 12000 bytes
"""
import time
import framebuf
import micropython
from machine import Pin, Timer

CMD_WRITE = 0x01
CMD_VCOM = 0x02
CMD_CLEAR = 0x04

BLACK = 0
WHITE = 1   # memory bit 1 = white (reflective)


class SharpLCD:
    """Framebuffer-backed driver. Draw into the buffer, then call show().

    spi must be mode 0 (polarity 0, phase 0). If it is configured LSB-first
    (recommended, firstbit=SPI.LSB) pass lsb_first=True; otherwise bits are
    reversed in software.
    cs, disp, extcomin may be Pin objects or GPIO numbers.
    Color: 0 = black, 1 = white.
    """

    def __init__(self, spi, cs, disp, extcomin=None, width=400, height=240,
                 lsb_first=True):
        self.spi = spi
        self.cs = cs if isinstance(cs, Pin) else Pin(cs, Pin.OUT)
        self.disp = disp if isinstance(disp, Pin) else Pin(disp, Pin.OUT)
        if extcomin is not None and not isinstance(extcomin, Pin):
            extcomin = Pin(extcomin, Pin.OUT)
        self.extcomin = extcomin
        self.width = width
        self.height = height
        self._bpl = width // 8          # data bytes per line
        self._lw = self._bpl + 2        # address + data + trailer

        # MONO_HMSB: bit 0 of each byte is the leftmost pixel (framebuf's naming
        # is confusing), which is what an LSB-first SPI transmits first.
        self._buf = bytearray(self._bpl * height)
        self._mvbuf = memoryview(self._buf)
        self.fb = framebuf.FrameBuffer(self._buf, width, height, framebuf.MONO_HMSB)

        self._rev = None
        if not lsb_first:
            self._rev = bytearray(256)
            for i in range(256):
                self._rev[i] = int("{:08b}".format(i)[::-1], 2)

        # Preassembled line frames: [address][data][0x00 trailer] per line
        self._tx = bytearray(self._lw * height)
        self._mvtx = memoryview(self._tx)
        for y in range(height):
            self._tx[y * self._lw] = self._b(y + 1)   # 1-based line address

        self._cmd = bytearray(1)
        self._dummy = bytearray(1)
        self._vcom = 0
        self._busy = False
        self._timer = None
        self._tick_ref = self._tick
        self._vcom_ref = self._vcom_update

        self._glyph = bytearray(512)
        self._pal = framebuf.FrameBuffer(bytearray(1), 2, 1, framebuf.MONO_HLSB)

        self.cs.value(0)
        self.disp.value(0)
        if self.extcomin is not None:
            self.extcomin.value(0)
        self.fb.fill(WHITE)
        self.clear()            # clear memory before turning the display on
        self.disp.value(1)

    def _b(self, v):
        return v if self._rev is None else self._rev[v]

    def _xfer(self, *chunks):
        """One CS-high transaction. Short sleeps meet the CS setup/hold times."""
        self._busy = True
        self.cs.value(1)
        time.sleep_us(6)
        try:
            for c in chunks:
                self.spi.write(c)
        finally:
            time.sleep_us(2)
            self.cs.value(0)
            self._busy = False

    def _vcom_bit(self):
        """M1 bit for the next command; toggles each use in software-VCOM mode."""
        if self.extcomin is not None:
            return 0
        self._vcom ^= 1
        return CMD_VCOM if self._vcom else 0

    def toggle_extcomin(self):
        if self.extcomin is not None:
            self.extcomin.value(not self.extcomin.value())

    def _vcom_update(self, _):
        # Software VCOM: a maintenance frame with only the M1 bit toggled
        if self._busy:
            return
        self._cmd[0] = self._b(self._vcom_bit())
        self._xfer(self._cmd, self._dummy)

    def _tick(self, _t):
        if self.extcomin is not None:
            self.toggle_extcomin()
        elif not self._busy:
            micropython.schedule(self._vcom_ref, 0)

    def start_vcom_timer(self, freq=1, timer_id=0):
        """Toggle VCOM at freq Hz (1-60). Required whenever the display is on."""
        self.stop_vcom_timer()
        # EXTCOMIN flips every tick, so tick at 2x for a freq Hz signal
        period = int(500 / freq) if self.extcomin is not None else int(1000 / freq)
        self._timer = Timer(timer_id)
        self._timer.init(period=period, mode=Timer.PERIODIC, callback=self._tick_ref)

    def stop_vcom_timer(self):
        if self._timer is not None:
            self._timer.deinit()
            self._timer = None

    def clear(self):
        """Clear the panel memory and the framebuffer to white."""
        self.fb.fill(WHITE)
        self._cmd[0] = self._b(CMD_CLEAR | self._vcom_bit())
        self._xfer(self._cmd, self._dummy)

    def show(self):
        self.show_lines(0, self.height - 1)

    def show_lines(self, first, last):
        """Send lines first..last (0-based, inclusive). Faster partial refresh."""
        first = max(first, 0)
        last = min(last, self.height - 1)
        if last < first:
            return
        bpl, lw = self._bpl, self._lw
        buf, tx, rev = self._mvbuf, self._tx, self._rev
        for y in range(first, last + 1):
            o = y * lw + 1
            src = y * bpl
            if rev is None:
                tx[o:o + bpl] = buf[src:src + bpl]
            else:
                for i in range(bpl):
                    tx[o + i] = rev[self._buf[src + i]]
        self._cmd[0] = self._b(CMD_WRITE | self._vcom_bit())
        self._xfer(self._cmd, self._mvtx[first * lw:(last + 1) * lw], self._dummy)

    # Drawing helpers (wrap framebuf)
    def fill(self, color):
        self.fb.fill(color)

    def pixel(self, x, y, color):
        self.fb.pixel(x, y, color)

    def rect(self, x, y, w, h, color, fill=False):
        self.fb.rect(x, y, w, h, color, fill)

    def line(self, x1, y1, x2, y2, color):
        self.fb.line(x1, y1, x2, y2, color)

    def invert(self):
        buf = self._buf
        for i in range(len(buf)):
            buf[i] ^= 0xFF

    def text(self, s, x, y, color=BLACK, font=None):
        """Draw s with top-left at (x, y). font is a font_to_py module
        (e.g. roboto_slab_small); None uses the built-in 8x8 font.
        Returns the x position after the last character."""
        if font is None:
            self.fb.text(s, x, y, color)
            return x + 8 * len(s)
        pal = self._pal
        pal.pixel(1, 0, color)      # glyph ink (1) -> color; 0 is transparent
        for ch in s:
            glyph, h, w = font.get_ch(ch)
            n = len(glyph)
            if n > len(self._glyph):
                self._glyph = bytearray(n)
            self._glyph[:n] = glyph
            # font_to_py pads each row to a whole byte, so the stride must be too
            # font_to_py: bit 7 is the leftmost pixel unless the font is reversed.
            # framebuf's naming is confusing: MONO_HLSB reads bit 7 as leftmost,
            # MONO_HMSB reads bit 0 as leftmost.
            gfmt = framebuf.MONO_HMSB if font.reverse() else framebuf.MONO_HLSB
            g = framebuf.FrameBuffer(self._glyph, w, h, gfmt, (w + 7) & ~7)
            self.fb.blit(g, x, y, 0, pal)
            x += w
        return x

    @staticmethod
    def text_width(s, font):
        if font is None:
            return 8 * len(s)
        return sum(font.get_ch(ch)[2] for ch in s)

    def power_off(self):
        self.stop_vcom_timer()
        self.disp.value(0)
        if self.extcomin is not None:
            self.extcomin.value(0)


def test(lcd=None, confirm=False):
    """Clear, draw border + text (both fonts) + stripes, then invert.

    Needs visual confirmation; pass confirm=True to be prompted for it.
    If lcd is None, one is built from pinmap and powered off afterwards.
    """
    from drivers import roboto_slab_small, roboto_slab_large
    own = lcd is None
    ok = True
    try:
        if own:
            from machine import SPI
            import pinmap
            # miso=None: omitted, SPI(2) on the S3 claims GPIO37 (octal PSRAM)
            spi = SPI(pinmap.LCD_SPI_ID, baudrate=2_000_000, polarity=0, phase=0,
                      bits=8, firstbit=SPI.LSB, sck=Pin(pinmap.LCD_SCK),
                      mosi=Pin(pinmap.LCD_MOSI), miso=None)
            lcd = SharpLCD(spi, pinmap.LCD_CS, pinmap.LCD_DISP, pinmap.LCD_EXTCOMIN,
                           pinmap.LCD_WIDTH, pinmap.LCD_HEIGHT)
        lcd.start_vcom_timer(1)
        w, h = lcd.width, lcd.height

        lcd.clear()
        lcd.rect(0, 0, w, h, BLACK)
        lcd.rect(3, 3, w - 6, h - 6, BLACK)
        lcd.text("Soil Board", 14, 10, BLACK, roboto_slab_large)
        lcd.text("Roboto Slab small font", 14, 70, BLACK, roboto_slab_small)
        lcd.text("Built-in 8x8 font", 14, 110, BLACK)
        for i in range(8):
            lcd.rect(14 + i * 24, 135, 12, 40, BLACK, fill=True)    # vertical bars
        for y in range(190, 230, 4):
            lcd.line(14, y, w - 14, y, BLACK)                       # horizontal lines
        lcd.line(0, 0, w - 1, h - 1, BLACK)
        lcd.line(0, h - 1, w - 1, 0, BLACK)
        lcd.show()
        print("Pattern shown")
        time.sleep(3)

        lcd.invert()
        lcd.show()
        print("Inverted")
        time.sleep(3)

        lcd.invert()
        lcd.show_lines(0, 59)       # partial refresh of the top 60 lines
        if confirm:
            ans = input("Did the pattern, text and inversion display correctly? [Y/n] ")
            ok = ans.strip().lower() != "n"
    except Exception as e:
        print("error:", e)
        ok = False
    finally:
        if own and lcd is not None:
            lcd.clear()
            lcd.power_off()
    print("[%s] display" % ("PASS" if ok else "FAIL"))
    return ok

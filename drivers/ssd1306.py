"""SSD1306 OLED driver (I2C), 128x64 or 128x32, 1-bit.

- Framebuffer-backed: draw with the framebuf methods (fill, pixel, line, rect,
  text, ...), then call show(). Color: 0 = pixel off, 1 = pixel on.
- The whole buffer is sent in one I2C transaction (1 KB; ~100 ms at 100 kHz,
  ~25 ms at 400 kHz). show() blocks for that long.
- The buffer is preallocated once; nothing is allocated per frame.
"""
import time
import framebuf

_CTRL_CMD = 0x00        # control byte: following bytes are commands
_CTRL_DATA = 0x40       # control byte: following bytes are display data

_SET_CONTRAST = 0x81
_DISPLAY_RAM = 0xA4     # show RAM contents
_NORMAL = 0xA6
_INVERSE = 0xA7
_DISPLAY_OFF = 0xAE
_DISPLAY_ON = 0xAF
_SET_MEM_MODE = 0x20
_SET_COL_ADDR = 0x21
_SET_PAGE_ADDR = 0x22
_SET_START_LINE = 0x40
_SET_SEG_REMAP = 0xA0   # | 1 = column 127 mapped to SEG0
_SET_MUX_RATIO = 0xA8
_SET_COM_SCAN = 0xC0    # | 8 = scan from COM[N-1] to COM0
_SET_DISP_OFFSET = 0xD3
_SET_CLK_DIV = 0xD5
_SET_PRECHARGE = 0xD9
_SET_COM_PINS = 0xDA
_SET_VCOM_DESEL = 0xDB
_SET_CHARGE_PUMP = 0x8D


class SSD1306(framebuf.FrameBuffer):
    def __init__(self, i2c, addr=0x3C, width=128, height=64, external_vcc=False,
                 rotate=False):
        """rotate=True turns the picture 180 degrees (display mounted upside down)."""
        if height not in (32, 64):
            raise ValueError("height must be 32 or 64")
        self.i2c = i2c
        self.addr = addr
        self.width = width
        self.height = height
        self.external_vcc = external_vcc
        self._flip = rotate
        self._pages = height // 8
        # [control byte 0x40][width * pages display bytes]
        self._buf = bytearray(1 + width * self._pages)
        self._buf[0] = _CTRL_DATA
        self._mv = memoryview(self._buf)
        super().__init__(self._mv[1:], width, height, framebuf.MONO_VLSB)
        self._cmdbuf = bytearray(2)
        self.present = True     # False once the display stopped answering (not
                                # connected or unplugged); then all I2C output is skipped
        self._glyph = bytearray(64)     # grows if a font needs more
        self._pal = framebuf.FrameBuffer(bytearray(1), 2, 1, framebuf.MONO_HLSB)
        self._init_display()

    # ---- low level ----

    def _cmd(self, cmd, arg=None):
        """Send one command (and optional argument byte). A display that does
        not answer sets self.present = False and later calls do nothing."""
        if not self.present:
            return
        cb = self._cmdbuf
        cb[0] = _CTRL_CMD
        cb[1] = cmd
        try:
            self.i2c.writeto(self.addr, cb)
            if arg is not None:
                cb[1] = arg
                self.i2c.writeto(self.addr, cb)
        except OSError:
            self.present = False

    def _init_display(self):
        self._cmd(_DISPLAY_OFF)
        self._cmd(_SET_MEM_MODE, 0x00)              # horizontal addressing
        self._cmd(_SET_START_LINE)
        self._cmd(_SET_SEG_REMAP | (0x00 if self._flip else 0x01))
        self._cmd(_SET_MUX_RATIO, self.height - 1)
        self._cmd(_SET_COM_SCAN | (0x00 if self._flip else 0x08))
        self._cmd(_SET_DISP_OFFSET, 0x00)
        self._cmd(_SET_COM_PINS, 0x02 if self.height == 32 else 0x12)
        self._cmd(_SET_CLK_DIV, 0x80)
        self._cmd(_SET_PRECHARGE, 0x22 if self.external_vcc else 0xF1)
        self._cmd(_SET_VCOM_DESEL, 0x30)
        self._cmd(_SET_CONTRAST, 0xFF)
        self._cmd(_DISPLAY_RAM)
        self._cmd(_NORMAL)
        self._cmd(_SET_CHARGE_PUMP, 0x10 if self.external_vcc else 0x14)
        self._cmd(_DISPLAY_ON)
        self.fill(0)
        self.show()

    # ---- public API ----

    def reconnect(self):
        """Try to bring the display back after it stopped answering, or
        re-initialise it (e.g. after it lost power). Returns self.present.
        Leaves a blank, switched-on screen; redraw and show() afterwards."""
        self.present = True
        self._init_display()        # sets present = False again if it is silent
        return self.present

    def show(self):
        """Send the framebuffer to the display (skipped if it is not present)."""
        if not self.present:
            return
        # column range 0..width-1, page range 0..pages-1
        try:
            self.i2c.writeto(self.addr, bytes((_CTRL_CMD, _SET_COL_ADDR, 0,
                                               self.width - 1)))
            self.i2c.writeto(self.addr, bytes((_CTRL_CMD, _SET_PAGE_ADDR, 0,
                                               self._pages - 1)))
            self.i2c.writeto(self.addr, self._buf)
        except OSError:
            self.present = False

    def text(self, s, x, y, color=1, font=None):
        """Draw s with top-left at (x, y). font is a font_to_py module
        (e.g. times_large); None uses the built-in 8x8 font.
        Returns the x position after the last character."""
        if font is None:
            super().text(s, x, y, color)
            return x + 8 * len(s)
        pal = self._pal
        pal.pixel(1, 0, color)      # glyph ink (1) -> color; 0 is transparent
        # font_to_py: bit 7 is the leftmost pixel unless the font is reversed.
        # framebuf's naming is confusing: MONO_HLSB reads bit 7 as leftmost,
        # MONO_HMSB reads bit 0 as leftmost.
        gfmt = framebuf.MONO_HMSB if font.reverse() else framebuf.MONO_HLSB
        for ch in s:
            glyph, h, w = font.get_ch(ch)
            n = len(glyph)
            if n > len(self._glyph):
                self._glyph = bytearray(n)
            self._glyph[:n] = glyph
            # rows are padded to whole bytes, so the stride must be too
            g = framebuf.FrameBuffer(self._glyph, w, h, gfmt, (w + 7) & ~7)
            self.blit(g, x, y, 0, pal)
            x += w
        return x

    @staticmethod
    def text_width(s, font):
        if font is None:
            return 8 * len(s)
        return sum(font.get_ch(ch)[2] for ch in s)

    def contrast(self, value):
        """0..255."""
        self._cmd(_SET_CONTRAST, value & 0xFF)

    def invert(self, on=True):
        """Invert the whole panel (hardware, no buffer change)."""
        self._cmd(_INVERSE if on else _NORMAL)

    def rotate(self, flip=True):
        """Rotate the picture by 180 degrees (applies to the next show())."""
        self._cmd(_SET_COM_SCAN | (0x00 if flip else 0x08))
        self._cmd(_SET_SEG_REMAP | (0x00 if flip else 0x01))

    def poweron(self):
        self._cmd(_SET_CHARGE_PUMP, 0x10 if self.external_vcc else 0x14)
        self._cmd(_DISPLAY_ON)

    def poweroff(self):
        self._cmd(_DISPLAY_OFF)
        self._cmd(_SET_CHARGE_PUMP, 0x10)


def test(i2c=None, addr=None, confirm=False):
    """Check the display answers on I2C, then draw border, text, lines, invert.

    Needs visual confirmation; pass confirm=True to be prompted for it.
    If i2c is None, the bus is built from pinmap.
    """
    ok = True
    try:
        import pinmap
        if i2c is None:
            from machine import I2C, Pin
            i2c = I2C(pinmap.I2C_ID, sda=Pin(pinmap.I2C_SDA),
                      scl=Pin(pinmap.I2C_SCL), freq=pinmap.I2C_FREQ)
        if addr is None:
            addr = pinmap.OLED_ADDR

        found = i2c.scan()
        present = addr in found
        print("[%s] SSD1306 at 0x%02X (bus: %s)" %
              ("PASS" if present else "FAIL", addr, [hex(a) for a in found]))
        if not present:
            return False

        d = SSD1306(i2c, addr, pinmap.OLED_WIDTH, pinmap.OLED_HEIGHT,
                    rotate=pinmap.OLED_ROTATE)
        w, h = d.width, d.height
        print("[PASS] initialised %dx%d" % (w, h))

        from drivers import times_large, times_small, special_characters, icons
        d.fill(0)
        d.rect(0, 0, w, h, 1)
        d.text("Soil Board", 8, 4, 1, times_large)
        d.hline(4, 26, w - 8, 1)
        d.text("SSD1306 %dx%d" % (w, h), 8, 31, 1, times_small)
        x = 8                       # all status icons
        for c in (icons.BATTERY_FULL, icons.BATTERY_2, icons.BATTERY_1,
                  icons.BOX_EMPTY, icons.BOX_CHECKED,
                  icons.BLE_CONNECTED, icons.BLE_DISCONNECTED, icons.DEGREE):
            x = d.text(c, x, 48, 1, special_characters) + 4
        d.show()
        print("Pattern shown")
        time.sleep(3)

        d.invert(True)
        print("Inverted")
        time.sleep(2)
        d.invert(False)

        for v in (0x00, 0x40, 0x80, 0xFF):
            d.contrast(v)
            time.sleep_ms(500)
        print("Contrast ramped")

        if confirm:
            ans = input("Did the pattern, text and inversion display correctly? [Y/n] ")
            ok = ans.strip().lower() != "n"
    except Exception as e:
        print("error:", e)
        ok = False
    print("[%s] oled" % ("PASS" if ok else "FAIL"))
    return ok

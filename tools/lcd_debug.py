"""Step-by-step display bring-up. Run: mpremote run tools/lcd_debug.py

Prints a numbered line before every step, so the last line shown before the
board resets is the step that crashed.
"""
import time
import gc
import machine
from machine import Pin, SPI

import pinmap


def step(n, msg):
    gc.collect()
    print("STEP %d: %s  (free=%d)" % (n, msg, gc.mem_free()))
    time.sleep_ms(300)


print("reset cause:", machine.reset_cause())
step(1, "import SharpLCD")
from drivers.sharp_lcd import SharpLCD, BLACK

step(2, "create SPI")
# miso=None is required: omitted, SPI(2) on the S3 claims GPIO37 (octal PSRAM)
spi = SPI(pinmap.LCD_SPI_ID, baudrate=2_000_000, polarity=0, phase=0, bits=8,
          firstbit=SPI.LSB, sck=Pin(pinmap.LCD_SCK), mosi=Pin(pinmap.LCD_MOSI),
          miso=None)
print(spi)

step(3, "create SharpLCD (allocates buffers, clears panel, DISP on)")
lcd = SharpLCD(spi, pinmap.LCD_CS, pinmap.LCD_DISP, pinmap.LCD_EXTCOMIN,
               pinmap.LCD_WIDTH, pinmap.LCD_HEIGHT)

step(4, "draw border into framebuffer")
lcd.rect(0, 0, lcd.width, lcd.height, BLACK)

step(5, "show() full frame")
lcd.show()

step(6, "start VCOM timer")
lcd.start_vcom_timer(1)

step(7, "built-in font text")
lcd.text("Built-in 8x8 font", 14, 20, BLACK)
lcd.show()

step(8, "import small font")
from drivers import roboto_slab_small

step(9, "small font text")
lcd.text("Small font", 14, 50, BLACK, roboto_slab_small)
lcd.show()

step(10, "import large font")
from drivers import roboto_slab_large

step(11, "large font text")
lcd.text("Soil Board", 14, 90, BLACK, roboto_slab_large)
lcd.show()

step(12, "done - leaving the image up for 30 s, then power off")
time.sleep(30)
lcd.clear()
lcd.power_off()
print("ALL STEPS OK")

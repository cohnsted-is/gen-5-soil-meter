# Soil Board – MicroPython on ESP32-S3

## Hardware
- MCU: ESP32-S3-WROOM-1-N16R8 (16 MB flash, 8 MB octal PSRAM), MicroPython 1.29
- USB: native USB (GPIO19/20), no USB-UART bridge. REPL appears as USB CDC.
- Peripherals:
  - TDR SDI-12 soil sensor (1200 baud, 7E1, single half-duplex data line)
  - SHT40 temperature/humidity (I2C)
  - LS027B7DH01 Sharp memory LCD (400x240, 1-bit, SPI, CS active HIGH, LSB first)
  - LED backlight for the display
  - Keypad

## Hardware details that affect code (FILL IN)
- Pin assignments: see pinmap.py (single source of truth; never hardcode pins elsewhere)
- I2C pull-ups on board: TODO
- SDI-12 interface circuit (level shifter, direction pin, inversion): TODO
- Backlight drive (direct GPIO / transistor, PWM capable): TODO
- Keypad type (matrix / individual buttons), active level, pull-ups: TODO
- Display VCOM: via EXTCOMIN pin or software toggle bit: TODO

## Reference docs
- SDI-12 spec v1.4, sensor manual, SHT40 datasheet, LS027B7DH01 datasheet (put PDFs in docs/)

## Workflow
- Claude Code cannot access the board. Deploy and run with mpremote:
  - `tools/deploy.sh` copies main.py, pinmap.py, drivers/ to the board
  - `mpremote run main.py` runs without saving
- User pastes serial output back for debugging.
- One component at a time; commit to git after each test passes.

## Conventions
- All pins come from pinmap.py
- Each driver is a class with a `test()` function/method returning True/False
- No long blocking sleeps inside drivers; keep them short and documented
- Keep memory use low: preallocate buffers, avoid string concatenation in loops
- Tests print `[PASS]` / `[FAIL]` lines and a final summary

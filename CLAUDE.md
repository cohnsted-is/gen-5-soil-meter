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
- SDI-12 interface circuit: hardware inverts the line (plain UART, break = TX pin low); DIR pin low = transmit, high = receive; own TX is echoed on RX (driver strips it); TX = GPIO43, RX = GPIO44 (the S3's UART0 pins, confirmed on the board); NEN_12V (GPIO39) low = sensor supply on. Sensor: Acclima TR315H at address 0.
- Battery: 3 AA (~3.8-4.5 V), 2 x 470k divider (ratio 2) to BATTERY_ADC (GPIO3, ADC1_CH2); the sensor's 12 V converter runs from the battery and sags it ~0.3 V when on
- Power policy: the sensor supply (NEN_12V) is off except during a measurement (power on -> I! -> C! -> D0! -> power off)
- Backlight drive (direct GPIO / transistor, PWM capable): TODO
- Keypad type (matrix / individual buttons), active level, pull-ups: TODO
- Display VCOM: via EXTCOMIN pin or software toggle bit: TODO

## Reference docs
- SDI-12 spec v1.4, sensor manual, SHT40 datasheet, LS027B7DH01 datasheet (put PDFs in docs/)

## Workflow
- The board is on COM5 (native USB) of the Windows dev PC, so Claude Code can deploy and run with mpremote
  (use PowerShell; the Bash tool's PATH may lack Python). Thonny must be disconnected (it holds the port).
  - `tools\deploy.ps1` copies main.py, selftest.py, pinmap.py, drivers/ to the board
  - main.py is the firmware (boot screen -> Push to Measure -> TDR values); it runs at every boot
  - `tools\deploy.ps1 -Run selftest.py` runs the hardware self-test; `-Exec "<python>"` runs a snippet
  - `tools\deploy.ps1 -NoDeploy -Run tools\lcd_debug.py` runs a local script as is
  - A crash resets the board and drops the USB port; the last output printed shows where it died
  - Deep sleep (6 min idle) also drops the USB port; press any key to wake the board before deploying
- Tests needing a person (keypad presses, seeing the backlight/display) cannot be judged by Claude; ask the user.
- `tools/deploy.sh` is the bash equivalent.
- One component at a time; commit to git after each test passes.

## Conventions
- All pins come from pinmap.py
- Each driver is a class with a `test()` function/method returning True/False
- No long blocking sleeps inside drivers; keep them short and documented
- Keep memory use low: preallocate buffers, avoid string concatenation in loops
- Tests print `[PASS]` / `[FAIL]` lines and a final summary

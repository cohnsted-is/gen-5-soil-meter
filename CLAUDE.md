# Earth Scout (gen-5 soil meter) – MicroPython on ESP32-S3

Handheld, battery-powered soil probe. Press SELECT: the firmware powers the SDI-12 TDR sensor, reads it plus
the SHT40 (air temp/RH), shows the values on the OLED, and answers text commands from a phone over BLE.

## Hardware
- MCU: ESP32-S3-WROOM-1-N16R8 (16 MB flash, 8 MB octal PSRAM), MicroPython 1.29
- USB: native USB (GPIO19/20), no USB-UART bridge. REPL appears as USB CDC (Linux `/dev/ttyACM0`, Windows COM5).
- Peripherals in use:
  - TDR SDI-12 soil sensor, Acclima TR315H at address 0 (1200 baud, 7E1, single half-duplex data line)
  - SHT40 temperature/humidity (I2C 0x44)
  - SSD1306 OLED, 128x64, I2C 0x3C, same bus as the SHT40 (400 kHz), mounted upside down (`OLED_ROTATE`)
  - Keypad: UP, SELECT, DOWN, BACKLIGHT buttons (individual, active low, internal pull-ups) + one status LED
  - Battery: 3 AA (~3.8-4.5 V), 2 x 470k divider (ratio 2) to BATTERY_ADC (GPIO3, ADC1_CH2)
- **Planned, not used by the firmware yet** (waiting on a PCB fix; the code is kept on purpose, do not delete):
  - LS027B7DH01 Sharp memory LCD (400x240, 1-bit, SPI, CS active HIGH, LSB first) -> `drivers/sharp_lcd.py`,
    `tools/lcd_debug.py`, `LCD_*` pins. Will replace or accompany the OLED once the next PCB revision is out.
  - LED backlight for that display (PWM) -> `drivers/backlight.py`, `BACKLIGHT` / `BACKUP_BACKLIGHT` pins.
    `selftest.py` still tests the backlight; `main.py` does not use it. The BACKLIGHT key exists but is unused.
  - `drivers/roboto_slab_*.py` fonts are for the Sharp LCD; the OLED uses `times_*` and `special_characters`.

## Hardware details that affect code
- Pin assignments: see pinmap.py (single source of truth; never hardcode pins elsewhere)
- SDI-12 interface circuit: hardware inverts the line (plain UART, break = TX pin low); DIR pin low = transmit,
  high = receive; own TX is echoed on RX (driver strips it); TX = GPIO43, RX = GPIO44 (the S3's UART0 pins,
  confirmed on the board); NEN_12V (GPIO39) low = sensor supply on.
- The sensor's 12 V converter runs from the battery and sags it ~0.3 V when on, so the battery is read at rest.
- Open hardware TODOs: I2C pull-up values; backlight drive circuit; Sharp LCD VCOM (EXTCOMIN pin vs software toggle).

## Firmware layout
- `main.py` – the firmware, runs at every boot. Single polling loop (10-20 ms sleeps):
  boot screen -> "Push to Measure" -> SELECT measures (~2-3 s, blocking) -> result pages (UP/DOWN switch,
  page 1: VWC, bulk EC, pore EC; page 2: air temp, humidity, soil temp). Values are shown in the user's
  temp/EC units from settings. Errors show "No reading"; an uncaught exception shows the error on the OLED.
  The OLED is optional: if it does not answer on I2C (not connected, or unplugged later) `SSD1306.present`
  becomes False and all display output is skipped; keys, BLE, standby LED blink, deep sleep and measurements still work.
- `settings.py` – persistent user settings in `settings.json` (temp_units C/F, ec_units uS/cm | dS/m,
  language (only "english" so far), ble_name). Only overrides of the defaults are stored; saves are atomic
  (write temp + rename); bad or corrupt files are ignored. Has a `test()`.
- `drivers/ble.py` – Nordic UART Service text link. The IRQ only buffers bytes; main loop parses/answers.
  Advertises always (also in standby); default name "Earth Scout" + last 2 chip-ID bytes.
  Commands are `{NAME, arg, ...}`, replies `{OK, ...}` or `{ERR, UNKNOWN|ARGS|VALUE}`:
  `{BAT}` battery volts, `{FWV}` firmware version, `{RST}` reset settings, `{LNG, english}`,
  `{UNT, F, dS/m}` temp and EC units, `{BTN, name}` BLE name. Handler: `handle_command()` in main.py.
  More commands: `{MOD}` / `{MOD, M|O}` mode (M = Meter+: keypad disabled, screen "Meter+ Mode"; O = On-Demand, the
  default at every boot, not saved), `{MES}` measure and reply `{OK, VWC, BulkEC, PoreEC, SoilTemp, AirTemp, RH}`
  (always C and uS/cm; switches to Meter+; `{ERR, MEAS}` on failure), `{RES}` resend the last `{MES}` data
  (`{ERR, NODATA}` before the first), `{RTC, unix}` set the clock (UTC), `{MOD, L, count, duration}` start logging.
- `datalog.py` – logging mode. `{MOD,L,10,3600}`: reading 1 now, last at `duration` s, evenly spaced; between readings
  the board deep-sleeps (timer + keys). Each timer wake-up (no display/BLE) measures, appends a line to `log.csv`
  (n, time = unix seconds from the RTC, vwc, bulk_ec, pore_ec, soil_temp, air_temp, rh; `--` if failed) and sleeps again; due times use the
  RTC clock so they do not drift. `logstate.json` exists only during a session; finding it after a non-timer,
  non-key boot = "Logging Interrupted" (log.csv kept, next session overwrites it). A key during a session shows
  "Logging, N out of M" (N = readings left) for 5 s. After the last reading: "Logging Complete" 10 s, then sleep;
  the next key/power-on shows it 5 s once more (`logdone` marker). Do not connect mpremote during a session: it
  interrupts a wake-up. Not downloadable over BLE yet.
- `power.py` – deep sleep (keys, plus an optional timer for logging).
  Output pins are held through sleep; any key wakes it via ext1 and restarts the firmware (`release_holds()` runs first).
- `ota.py` – OTA firmware update into the idle app slot (`{OTA, BEGIN|DATA|END|ABORT, ...}`), see `docs/ota.md`.
  Needs a two-slot partition table (`build/`, `tools/build_firmware.sh`; custom MicroPython build, flashed once
  over USB). Prepared offline, host-tested (`python tools/test_ota_host.py`), NOT yet run on the board.
- `drivers/` – `sdi12`, `sht40`, `battery`, `keypad`, `ssd1306`, `ble`, plus the planned `sharp_lcd`/`backlight`;
  `icons.py` names the glyphs of the `special_characters` icon font; `times_*`/`roboto_slab_*` are fonts.
- `version.py` – `FIRMWARE_VERSION` (reported by `{FWV}` and shown on the boot screen; bump on releases).
- `manifest.py` – freeze manifest for building MicroPython with the firmware frozen in. Add new files to it.
- `selftest.py` – hardware self-test (SHT40, backlight, keypad, OLED, display, SDI-12, battery, BLE, settings).
  The keypad test needs a person to press the 4 keys within 15 s.

## Power policy
- Sensor supply (NEN_12V) is off except during a measurement: power on -> I! -> C! -> D0! -> power off.
- CPU runs at 80 MHz after the boot screen (>= 80 MHz keeps I2C and the 1200 baud UART unaffected; 20 MHz broke USB).
- Standby: 3 min without a key -> OLED off, keypad LED blinks (the waking key press is not acted on).
  Deep sleep: 3 more min in standby with no phone connected -> USB and BLE drop; any key restarts the firmware.

## Reference docs (docs/)
- LS027B7DH01 datasheet, ESP32-S3-WROOM-1 datasheet. Still to add: SDI-12 spec v1.4, sensor manual,
  SHT40 and SSD1306 datasheets.

## Workflow
Development happens on both a Linux and a Windows machine; both must be able to deploy and test.
Keep `tools/deploy.sh` and `tools/deploy.ps1` in sync (same options and file list).
Thonny (or any serial monitor) must be disconnected: it holds the port.

- **Linux**: one-time `tools/setup.sh` (project-local `.venv` with mpremote; needs `python3-venv` and
  membership of the `dialout` group). Then:
  - `tools/deploy.sh` copies main.py, selftest.py, pinmap.py, settings.py, version.py, power.py, datalog.py, ota.py, drivers/
  - `tools/deploy.sh --run selftest.py` deploys then runs the hardware self-test
  - `tools/deploy.sh --exec "<python>"` runs a snippet; `--no-deploy --run tools/sdi12_debug.py` runs a local script as is
  - `--port /dev/ttyACM0` overrides auto-detect
- **Windows** (board usually on COM5; use PowerShell, the Bash tool's PATH may lack Python): one-time
  `tools\setup.ps1`. Then `tools\deploy.ps1 [-Run FILE] [-Exec "<python>"] [-NoDeploy] [-Port COM5]`.
- After deploying, `mpremote connect auto reset` restarts the board into main.py.
- A crash resets the board and drops the USB port; the last output printed shows where it died.
  Deep sleep also drops the USB port; press any key to wake the board before deploying (if mpremote reports
  "could not enter raw repl", the board is asleep or hung: wake or reset it).
- Tests needing a person (keypad presses, seeing the display/LED) cannot be judged by Claude; ask the user.
- One component at a time; commit to git after each test passes.
- Branches: work on feature branches, merge into `main`.

## Conventions
- All pins come from pinmap.py
- Each driver is a class with a `test()` function/method returning True/False
- No long blocking sleeps inside drivers; keep them short and documented
- Keep memory use low: preallocate buffers, avoid string concatenation in loops
- Tests print `[PASS]` / `[FAIL]` lines and a final summary

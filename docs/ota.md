# Over-the-air (OTA) firmware updates

**Status: a full update has run on the board** (PC over BLE, `ota_0` -> `ota_1`, survives a reset, i.e. the
rollback was cancelled). Rollback tested: a crashing image (5.1.1.CRASH) was installed over BLE and the board came back on the
previous slot (5.1.1.UPDATE, `ota_0`) within 20 s; `ota_1` still holds the crashing image. Not yet tested:
an update from the phone, a low battery, an interrupted transfer.
Older note, partly out of date: prepared offline, nothing of this had run on the board. The firmware side (`ota.py`,
`{OTA, ...}` commands in `main.py`) is host-tested against a fake partition (`tools/test_ota_host.py`).
The build files (`build/`, `tools/build_firmware.sh`) and the PC/Web Bluetooth push tools
(`tools/ota_push.py`, `tools/ota_web.html`) are drafts that still have to be run once.

## Why a custom build

The stock `ESP32_GENERIC_S3` MicroPython builds (including `SPIRAM_OCT`) use `partitions-4MiBplus.csv`:
one `factory` app slot, no OTA. OTA writes the new image into the *idle* slot and then boots it, so the
board needs two app slots. MicroPython ships OTA tables only for 4 MB and 8 MB flash, not 16 MB, so
`build/partitions-16MiB-ota.csv` defines one for the N16R8:

| name | type | offset | size |
|---|---|---|---|
| nvs | data | 0x9000 | 0x4000 |
| otadata | data | 0xd000 | 0x2000 |
| phy_init | data | 0xf000 | 0x1000 |
| ota_0 | app | 0x10000 | 3 MB |
| ota_1 | app | 0x310000 | 3 MB |
| vfs | data (fat) | 0x610000 | 0x9F0000 (~9.9 MB) |

`vfs` is MicroPython's filesystem (settings.json, log files). **Check before the first flash** (see below)
that this matches what MicroPython 1.30 expects for its filesystem partition.

Rollback is on (`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y`, already in MicroPython's `sdkconfig.base`).

## One-time setup

1. **Look at the current board** (after any logging session; mpremote interrupts a session):
   `esp32.Partition.find(esp32.Partition.TYPE_APP)` / `.info()` to confirm a single `factory` slot, and
   note the MicroPython version (`import sys; sys.version`). Build the **same version** of MicroPython.
2. **Back up the flash** (16 MB): `esptool --chip esp32s3 -p COM5 read_flash 0 0x1000000 backup.bin`
   (put the board in download mode first: hold GPIO0 low while resetting).
3. **Build** on Linux/WSL with ESP-IDF active:
   `tools/build_firmware.sh --mpy-dir ~/micropython` -> `dist/firmware.bin` (combined) and
   `dist/micropython.bin` (app only). The firmware (everything in `manifest.py`) is frozen into it.
4. **Flash the combined image once over USB:**
   `esptool --chip esp32s3 -p COM5 -b 460800 write_flash -z 0x0 dist/firmware.bin`
   This **erases the filesystem**: settings.json and the log files are gone (settings fall back to defaults).
5. Boot, check `{FWV}` over BLE, then try an update (below).

Because the firmware is frozen, `deploy.ps1` is no longer how code gets onto a production board; it
stays useful for development builds that keep the `.py` files on the filesystem (files on the
filesystem override frozen ones).

## Updating

```
pip install bleak
python tools/ota_push.py dist/micropython.bin --name "Earth Scout"
```

### Testing the transfer (no mobile app, no install)

| tool | where | how |
|---|---|---|
| `tools/ota_push.py` | PC with Bluetooth LE (Windows/Linux/macOS), Python + `pip install bleak` | `python tools/ota_push.py --test --test-size 1700000` |
| `tools/ota_web.html` | Chrome/Edge with Web Bluetooth: PC, or an Android phone if the page is served over HTTPS (not iOS) | `python -m http.server 8000` in `tools/`, open `http://localhost:8000/ota_web.html` |

`--test` sends random data (or a real `.bin`) and has the board check its SHA-256, but **does not install
or reboot**. It also works on the *stock single-app firmware* (the data is received and hashed, not stored),
so the BLE speed can be measured before the custom build exists. On a two-slot build a test also writes the
idle slot and verifies it by reading it back. Generic BLE apps (nRF Connect, LightBlue) cannot do this: they
can only write a few bytes by hand, not stream a 1.7 MB file.

### Protocol

Control uses the text commands on the Nordic UART link; the image itself goes over a separate **binary**
OTA service (`7C5B0001-6B1E-4C3E-9A52-2E5C0A7D0001`), because base64 text with one request in flight
needs several minutes.

| command (Nordic UART) | reply | notes |
|---|---|---|
| `{OTA, BEGIN, size, sha256hex}` | `{OK}` | picks the idle slot; display shows "Updating" and the progress |
| `{OTA, BEGIN, size, sha256hex, T}` | `{OK}` | transfer test (see above) |
| `{OTA, END}` | `{OK}` | reads the slot back from flash, checks its SHA-256, arms the new slot, resets |
| `{OTA, END, T}` | `{OK}` | test: verifies, does not arm or reset |
| `{OTA, ABORT}` | `{OK}` | forget a half-written update (also done when the phone disconnects) |

Data (write without response to `...0002`): frames `u32 LE offset | u16 LE length | data`, one or more per
write; use the largest payload the MTU allows (MTU 247 -> 239 image bytes). Keep up to **16 KB in flight**.
Acks (notify on `...0003`), 5 bytes `u8 status | u32 LE value`:

| status | meaning |
|---|---|
| 0 | OK: `value` bytes are stored. Sent about every 4 KB and at the end. |
| 1 | GAP: a frame was lost, resend from offset `value` |
| 2 | ERR: `value` indexes `VALUE, NOOTA, SIZE, STATE, OFFSET, HASH`; the update is aborted |

If acks stop for ~2 s, resend from the last acked offset: data the board already has is ignored and answered
with a fresh ack. When everything is acked, send `{OTA, END}` and wait up to 60 s (it hashes the slot).

Text errors: `{ERR, BUSY}` (a logging session is running), `BATT` (battery under `OTA_MIN_BATTERY_V`, 3.8 V),
`NOOTA`, `SIZE`, `HASH`, `STATE`, `VALUE`, `ARGS`.

### Speed (target: under 5 minutes)

A ~1.7 MB image needs about 6 KB/s to fit in 5 minutes. Windowed binary frames over BLE normally reach tens of
KB/s (roughly 20-60 s for the image); the old text/base64 stop-and-wait design was about 3-5 KB/s, which is
why it was replaced. The limits are the connection interval chosen by the phone/PC and flash writes
(~50 ms per 4 KB block, buffered by the window). **Measured on the board (Windows PC, MTU 247, no
retries): 15.5 KB/s, 1.7 MB in 107 s; a real 1.8 MB update took 113 s plus the read-back verify.** Possible further steps if it is too slow: raise the CPU clock during the
update, send the image deflate-compressed, or update only the changed part.

## Safety

- The running slot is never written, so an interrupted or failed update leaves the working firmware.
- After the first boot of a new image the firmware calls `mark_app_valid_cancel_rollback()` (in `main()`,
  once BLE is up). If it resets before that, the bootloader goes back to the old image.
  Note that a deep-sleep wake-up *is* a reset: a new image must reach that point before it sleeps.
- After `set_boot()` the board must hard reset, not deep sleep (MicroPython docs); `main.py` does.
- Do not update while logging (`BUSY`); the battery is checked first.

## Still to decide / do

- **Authenticity.** As it stands anyone who can connect over BLE could send an image. Secure Boot v2
  makes the bootloader reject images not signed with your key (and ESP-IDF OTA checks the signature
  itself); together with flash encryption this also covers "nobody reads or runs their own code".
  Those eFuse steps are irreversible and not done here. At minimum require a bonded BLE connection.
- Verify on the bench: the vfs partition entry, the board variant files, that `micropython.bin` fits
  in 3 MB, the real chunk speed over BLE, rollback by sending an image that crashes at start.
- **Rollback only on a reset.** The bootloader rolls back when a not-yet-validated image resets. `main.py` catches an
  uncaught Python exception, shows it on the display and stops at the REPL *without* a reset, so a new image
  that fails that way would sit there until a power cycle. Consider resetting after the error screen while the
  image is still unvalidated (a hard crash, as in the 5.1.1.CRASH test, does roll back by itself).
- `ota_push.py` and `ota_web.html` are untested on hardware (the protocol itself is host-tested with lost
  frames, lost acks and joined frames in `tools/test_ota_host.py`); the mobile app has to implement the
  same sequence. Whether Windows/Android negotiate the 247-byte MTU and which connection interval they
  pick decides the real speed.

# Over-the-air (OTA) firmware updates

**Status: prepared offline, nothing of this has run on the board yet.** The firmware side (`ota.py`,
`{OTA, ...}` commands in `main.py`) is host-tested against a fake partition (`tools/test_ota_host.py`).
The build files (`build/`, `tools/build_firmware.sh`) and the PC push tool (`tools/ota_push.py`) are
drafts that still have to be run once.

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

`vfs` is MicroPython's filesystem (settings.json, log.csv). **Check before the first flash** (see below)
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
   This **erases the filesystem**: settings.json and log.csv are gone (settings fall back to defaults).
5. Boot, check `{FWV}` over BLE, then try an update (below).

Because the firmware is frozen, `deploy.ps1` is no longer how code gets onto a production board; it
stays useful for development builds that keep the `.py` files on the filesystem (files on the
filesystem override frozen ones).

## Updating

```
pip install bleak
python tools/ota_push.py dist/micropython.bin --name "Earth Scout"
```

Protocol (text commands over the same Nordic UART link; **one request in flight, wait for each reply**):

| command | reply | notes |
|---|---|---|
| `{OTA, BEGIN, size, sha256hex}` | `{OK}` | picks the idle slot; display shows "Updating" |
| `{OTA, DATA, offset, base64}` | `{OK, bytes_stored}` | offset must equal bytes stored; the last chunk may be repeated |
| `{OTA, END}` | `{OK}` | checks SHA-256 of the stream **and of what was read back from flash**, arms the new slot, resets |
| `{OTA, ABORT}` | `{OK}` | forget a half-written update |

Errors: `{ERR, BUSY}` (a logging session is running), `BATT` (battery under `OTA_MIN_BATTERY_V`, 3.8 V),
`NOOTA` (no idle slot: single-app layout), `SIZE`, `OFFSET`, `HASH`, `VERIFY`, `STATE`, `VALUE`, `ARGS`.
Use chunks of about 512 image bytes (about 700 base64 characters; the BLE receive buffer is 1024 bytes).
Expect a few minutes for a ~2 MB image.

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
- `ota_push.py` is untested (needs `bleak`); the mobile app has to implement the same sequence.

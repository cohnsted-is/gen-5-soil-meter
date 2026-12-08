#!/usr/bin/env bash
# Build MicroPython for the Earth Scout board: 16 MB flash with OTA slots and this
# firmware frozen in (manifest.py). Run on Linux or WSL. DRAFT: not built yet, see docs/ota.md.
#
# Needs: a MicroPython checkout of the SAME version as the board runs (the board reported
#        v1.30.0-preview) and ESP-IDF set up (source $IDF_PATH/export.sh) in this shell.
#
#   tools/build_firmware.sh --mpy-dir ~/micropython
#
# Output in dist/:
#   firmware.bin      combined image (bootloader + partition table + app) for the FIRST flash over USB
#   micropython.bin   the app image only: this is what {OTA, ...} sends to the board
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$PWD"
MPY_DIR=""
while [ $# -gt 0 ]; do
    case "$1" in
        --mpy-dir) MPY_DIR="${2:?--mpy-dir needs a path}"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done
[ -n "$MPY_DIR" ] && [ -d "$MPY_DIR/ports/esp32" ] || { echo "Give --mpy-dir <micropython checkout>" >&2; exit 1; }
command -v idf.py >/dev/null || { echo "ESP-IDF not active: source \$IDF_PATH/export.sh first" >&2; exit 1; }
MPY_DIR="$(cd "$MPY_DIR" && pwd)"
echo "MicroPython: $(git -C "$MPY_DIR" describe --tags --always)"
echo "ESP-IDF:     $(idf.py --version)"

# our board definition and partition table go into the checkout
cp -r build/boards/EARTH_SCOUT "$MPY_DIR/ports/esp32/boards/"
cp build/partitions-16MiB-ota.csv "$MPY_DIR/ports/esp32/"

make -C "$MPY_DIR/mpy-cross" -j"$(nproc)"
make -C "$MPY_DIR/ports/esp32" BOARD=EARTH_SCOUT submodules
make -C "$MPY_DIR/ports/esp32" BOARD=EARTH_SCOUT FROZEN_MANIFEST="$REPO/manifest.py" -j"$(nproc)"

OUT="$MPY_DIR/ports/esp32/build-EARTH_SCOUT"
mkdir -p dist
cp "$OUT/firmware.bin" dist/firmware.bin
cp "$OUT/micropython.bin" dist/micropython.bin
echo
ls -l dist/firmware.bin dist/micropython.bin
echo "app image sha256: $(sha256sum dist/micropython.bin | cut -d' ' -f1)"
echo "app slot size is 0x300000 (3145728 bytes); micropython.bin must be smaller."
echo "First flash: see docs/ota.md. Updates afterwards: python tools/ota_push.py dist/micropython.bin"

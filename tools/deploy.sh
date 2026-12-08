#!/usr/bin/env bash
# Copy project files to the board with mpremote, optionally run something.
# Linux/macOS equivalent of tools/deploy.ps1 (same options).
#
#   tools/deploy.sh                              deploy only
#   tools/deploy.sh --run main.py                deploy, then run main.py (not saved)
#   tools/deploy.sh --run selftest.py            deploy, then run the hardware self-test
#   tools/deploy.sh --exec "import settings; settings.test()"
#   tools/deploy.sh --no-deploy --run tools/lcd_debug.py
#   tools/deploy.sh --port /dev/ttyACM0 ...      (default: auto-detect)
#
# First time on a machine: tools/setup.sh
set -euo pipefail

PORT=auto; RUN=""; EXEC=""; DEPLOY=1
while [ $# -gt 0 ]; do
    case "$1" in
        --port) PORT="$2"; shift 2;;
        --run) RUN="$2"; shift 2;;
        --exec) EXEC="$2"; shift 2;;
        --no-deploy) DEPLOY=0; shift;;
        -h|--help) sed -n '2,12p' "$0"; exit 0;;
        *) PORT="$1"; shift;;       # a bare argument is the port (old usage)
    esac
done

cd "$(dirname "$0")/.."
if [ -x .venv/bin/mpremote ]; then MPREMOTE=.venv/bin/mpremote
elif command -v mpremote >/dev/null; then MPREMOTE=mpremote
else echo "mpremote not found. Run tools/setup.sh" >&2; exit 1; fi

mp() { "$MPREMOTE" connect "$PORT" "$@"; }

if [ "$DEPLOY" = 1 ]; then
    mp fs mkdir :drivers 2>/dev/null || true    # fails if it exists; fine
    for f in pinmap.py settings.py version.py power.py datalog.py ota.py main.py selftest.py; do
        mp fs cp "$f" ":$f"
    done
    for f in drivers/*.py; do mp fs cp "$f" ":$f"; done
    echo "Deployed."
fi

[ -n "$RUN" ] && mp run "$RUN"
[ -n "$EXEC" ] && mp exec "$EXEC"
exit 0

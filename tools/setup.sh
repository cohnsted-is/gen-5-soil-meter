#!/usr/bin/env bash
# One-time setup on Linux/macOS: install mpremote in a project-local venv (.venv)
# and check the serial port permission.
set -euo pipefail
cd "$(dirname "$0")/.."
if ! python3 -m venv .venv 2>/dev/null; then
    rm -rf .venv
    echo "python3 venv support is missing. On Debian/Ubuntu run:" >&2
    echo "    sudo apt install python3-venv" >&2
    echo "then run tools/setup.sh again." >&2
    exit 1
fi
.venv/bin/pip install --quiet --upgrade mpremote
echo "mpremote: $(.venv/bin/mpremote version)"
if [ "$(uname)" = Linux ] && ! id -nG | tr ' ' '\n' | grep -qx dialout; then
    echo "You are not in the 'dialout' group, so the USB serial port is not accessible. Run:" >&2
    echo "    sudo usermod -aG dialout \$USER" >&2
    echo "then log out and back in." >&2
    exit 1
fi
echo "Setup OK. Try: tools/deploy.sh --run selftest.py"

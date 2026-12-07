#!/usr/bin/env bash
# Copy project files to the board using mpremote.
# Usage: tools/deploy.sh [port]   (e.g. tools/deploy.sh COM5 or /dev/ttyACM0)
set -euo pipefail
PORT="${1:-auto}"
MP="mpremote connect $PORT"

$MP fs mkdir :drivers 2>/dev/null || true
$MP fs cp pinmap.py :pinmap.py
$MP fs cp settings.py :settings.py
$MP fs cp version.py :version.py
$MP fs cp power.py :power.py
$MP fs cp drivers/*.py :drivers/
$MP fs cp main.py :main.py
echo "Deployed. Run with: mpremote connect $PORT run main.py"

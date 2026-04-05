#!/usr/bin/env bash
# System Monitor — Linux/WSL Launcher
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo ""
echo "  ============================================"
echo "       System Monitor — Linux Launcher"
echo "  ============================================"
echo ""
echo "  [*] Checking system..."

# Check Python 3
if ! command -v python3 &>/dev/null; then
    echo "  [!] Python 3 not found."
    echo "      Install it:  sudo apt install python3"
    exit 1
fi
echo "  [*] Python 3: $(python3 --version 2>&1)"

# Check optional tools
if command -v nvidia-smi &>/dev/null; then
    echo "  [*] nvidia-smi: found (GPU stats enabled)"
else
    echo "  [!] nvidia-smi: not found (GPU stats disabled)"
    echo "      Install NVIDIA drivers for GPU monitoring."
fi

if command -v sensors &>/dev/null; then
    echo "  [*] lm-sensors: found (temps enabled)"
else
    echo "  [!] lm-sensors: not found (temps disabled)"
    echo "      Install:  sudo apt install lm-sensors"
fi

echo ""
echo "  [*] Starting monitor... (Ctrl+C to quit)"
echo ""
sleep 1
exec python3 "$SCRIPT_DIR/monitor.py" "$@"

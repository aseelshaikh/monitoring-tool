#!/usr/bin/env python3
"""
System Monitor — Universal Launcher
=====================================
Detects your OS, installs what's needed, and starts the monitor.

  Windows:  python start.py   (or double-click start.bat)
  Linux:    python3 start.py  (or ./start.sh)
"""
import os
import platform
import subprocess
import sys


def banner():
    print()
    print("  ╔══════════════════════════════════════════╗")
    print("  ║       System Monitor — Setup & Run       ║")
    print("  ╠══════════════════════════════════════════╣")
    print(f"  ║  OS:   {platform.system():34s} ║")
    print(f"  ║  Arch: {platform.machine():34s} ║")
    print("  ╚══════════════════════════════════════════╝")
    print()


def find_script(name):
    """Find a script relative to this file's directory."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), name)


def run_windows():
    script = find_script("monitor-v2.ps1")
    if not os.path.exists(script):
        print("  [ERROR] monitor-v2.ps1 not found!")
        print("  Make sure all files are in the same folder.")
        input("\n  Press Enter to exit...")
        sys.exit(1)

    print("  [*] Detected: Windows")
    print("  [*] Starting PowerShell monitor...")
    print("  [*] LibreHardwareMonitor will be downloaded automatically if needed.")
    print("  [*] Tip: Run as Administrator for full sensor data (temps, voltages).")
    print()
    print("  Starting in 2 seconds...")
    print()

    # Launch in a new window so the user gets the full TUI experience
    subprocess.run([
        "powershell.exe", "-ExecutionPolicy", "Bypass", "-NoProfile",
        "-Command",
        f'Start-Process powershell.exe -ArgumentList "-ExecutionPolicy Bypass -NoProfile -File \'{script}\'" -Verb RunAs'
    ])


def run_linux():
    script = find_script("monitor.py")
    if not os.path.exists(script):
        print("  [ERROR] monitor.py not found!")
        print("  Make sure all files are in the same folder.")
        sys.exit(1)

    print("  [*] Detected: Linux")
    print()

    # Check for optional tools
    missing = []
    try:
        subprocess.run(["nvidia-smi", "--version"], capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        missing.append(("nvidia-smi", "NVIDIA GPU stats", "Install NVIDIA drivers"))
    try:
        subprocess.run(["sensors", "--version"], capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        missing.append(("lm-sensors", "CPU/Board temperatures", "sudo apt install lm-sensors"))

    if missing:
        print("  [!] Optional tools not found (monitor works without them):")
        for name, desc, fix in missing:
            print(f"      - {name}: {desc}")
            print(f"        Install: {fix}")
        print()

    print("  [*] Starting monitor...")
    print()
    os.execvp(sys.executable, [sys.executable, script])


def main():
    banner()
    system = platform.system()

    if system == "Windows":
        run_windows()
    elif system == "Linux":
        run_linux()
    else:
        print(f"  [!] Unsupported OS: {system}")
        print("  Supported: Windows, Linux")
        sys.exit(1)


if __name__ == "__main__":
    main()

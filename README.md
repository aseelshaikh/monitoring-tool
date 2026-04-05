# System Monitor (btop-style)

A real-time terminal dashboard that shows your CPU, GPU, RAM, storage, temperatures, voltages, fans, and power — all with live graphs. Works on **Windows** and **Linux**.

![No external dependencies on Linux. Auto-installs everything on Windows.]

---

## How to Use (Pick Your OS)

### Windows

1. Download/clone this repo
2. **Double-click `monitor.bat`** — that's it!

On first run it automatically downloads what it needs (~6MB). No manual setup.

> **Want full sensor data?** Right-click `monitor.bat` → **Run as Administrator**. This unlocks CPU temperatures, motherboard voltages, and fan speeds.

### Linux / WSL

1. Download/clone this repo
2. Run:
   ```bash
   chmod +x monitor.sh
   ./monitor.sh
   ```

It checks for optional tools and tells you what to install if anything's missing.

### Universal (Python on any OS)

If you have Python 3 installed on either Windows or Linux:
```
python3 start.py
```
It detects your OS and runs the right version.

---

## What You'll See

- **CPU** — Total usage, per-thread loads, clock speed, power draw + live graph
- **RAM** — Used/total with percentage + live graph
- **GPU** — Usage, VRAM, temperature (core/hot spot/memory), voltage, clocks, power + live graph
- **Storage** — Per-drive usage bars
- **Temperatures** — All sensors with history graph
- **Voltages** — GPU, CPU, motherboard readings
- **Fans** — RPM for detected fans
- **Power** — Per-component power draw

---

## Requirements

| | Windows | Linux |
|--|---------|-------|
| **Must have** | PowerShell 5.1+ (built-in) | Python 3.6+ |
| **Auto-installed** | LibreHardwareMonitor | — |
| **Optional** | Run as Admin (full sensors) | `nvidia-smi` (GPU), `lm-sensors` (temps) |

To install optional Linux tools:
```bash
sudo apt install lm-sensors    # temperatures & voltages
sudo sensors-detect --auto      # detect your sensors
```

---

## Files

| File | What it does |
|------|-------------|
| `monitor.bat` | **Windows** — double-click to run |
| `monitor.sh` | **Linux** — run in terminal |
| `start.py` | **Universal** — auto-detects OS and runs |
| `monitor-v2.ps1` | Windows monitor engine (PowerShell) |
| `monitor.py` | Linux monitor engine (Python) |

---

## Options

| Flag | Default | Description |
|------|---------|-------------|
| `--interval` / `-Interval` | `1.0` | Refresh speed in seconds |
| `--mount` (Linux) | `/` | Which disk to monitor |
| `-LhmDir` (Windows) | `%LOCALAPPDATA%\...` | Custom install path for LibreHardwareMonitor |

Example: `./monitor.sh --interval 0.5`

---

## FAQ

**Q: The graphs show `?` instead of blocks on Windows**
A: Make sure you're using Windows Terminal (not the old cmd.exe window).

**Q: No temperature/voltage data on Windows**
A: Right-click `monitor.bat` → Run as Administrator.

**Q: No GPU data on Linux**
A: Install NVIDIA drivers so `nvidia-smi` works.

**Q: Can I uninstall?**
A: Just delete the folder. On Windows, LHM is stored in `%LOCALAPPDATA%\LibreHardwareMonitor` — delete that too if you want.

Optional refresh interval:

```bash
python3 monitor.py --interval 0.5
```

Optional mount point for storage panel:

```bash
python3 monitor.py --mount /
```

Press `Ctrl+C` to quit.

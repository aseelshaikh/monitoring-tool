#!/usr/bin/env python3
"""btop-style real-time Linux system monitor.

Faithful Python port of monitor-v2.ps1: two-column boxed layout, Braille graphs,
per-core CPU, top processes, network panel, alt-screen-buffer, atomic
flicker-free frame writes.

Linux data sources: /proc/stat, /proc/meminfo, /proc/net/dev, /proc/[pid]/*,
/proc/uptime, /proc/cpuinfo, /sys/class/thermal, /sys/class/power_supply,
nvidia-smi, lm-sensors (`sensors -j`).
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from datetime import datetime
from typing import Deque, Dict, List, Optional, Tuple


# ── Constants ─────────────────────────────────────────────────────────────────

ESC = "\033"
HISTORY_SIZE = 120

# Box drawing
TL, TR, BL, BR = "╭", "╮", "╰", "╯"  # rounded corners
H, V = "─", "│"
LT, RT = "├", "┤"  # T-junctions

# Block / fill / arrows
BLOCK_FULL = "█"
BLOCK_DASH = "─"
ARROW_DN = "▼"
ARROW_UP = "▲"
DEG = "°"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
NCPU = os.cpu_count() or 1


# ── ANSI / layout helpers ─────────────────────────────────────────────────────

def C(text: str, code: str) -> str:
    return f"{ESC}[{code}m{text}{ESC}[0m"


def visible_len(s: str) -> int:
    return len(ANSI_RE.sub("", s))


def pad_right(s: str, w: int) -> str:
    vlen = visible_len(s)
    if vlen >= w:
        return ANSI_RE.sub("", s)[:w]
    return s + " " * (w - vlen)


# ── Braille graph (2 cols × 4 rows of dots per char) ──────────────────────────

def braille_graph(values, width: int, height: int, max_val: float, color_code: str) -> List[str]:
    LD = (0x40, 0x04, 0x02, 0x01)  # left col bottom→top
    RD = (0x80, 0x20, 0x10, 0x08)  # right col bottom→top
    total_dots = height * 4
    data_w = width * 2

    src = list(values)
    pts = [0.0] * data_w
    if len(src) >= data_w:
        skip = len(src) - data_w
        for j in range(data_w):
            pts[j] = float(src[skip + j])
    else:
        off = data_w - len(src)
        for j in range(len(src)):
            pts[off + j] = float(src[j])

    heights = [0] * data_w
    for i in range(data_w):
        if max_val > 0 and pts[i] > 0:
            norm = max(0.0, min(pts[i] / max_val, 1.0))
            heights[i] = max(1, int(round(norm * total_dots)))

    rows: List[str] = []
    for r in range(height):
        base = (height - 1 - r) * 4
        chars = []
        for c in range(width):
            b = 0x2800
            lh = heights[c * 2]
            rh = heights[c * 2 + 1]
            if base < lh:     b |= LD[0]
            if base + 1 < lh: b |= LD[1]
            if base + 2 < lh: b |= LD[2]
            if base + 3 < lh: b |= LD[3]
            if base < rh:     b |= RD[0]
            if base + 1 < rh: b |= RD[1]
            if base + 2 < rh: b |= RD[2]
            if base + 3 < rh: b |= RD[3]
            chars.append(chr(b))
        rows.append(C("".join(chars), color_code))
    return rows


# ── Progress bar ──────────────────────────────────────────────────────────────

def progress_bar(pct: float, width: int, fill_color: str, empty_color: str) -> str:
    pct = max(0.0, min(pct, 100.0))
    filled = max(0, min(int(round(pct / 100 * width)), width))
    empty = width - filled
    return C(BLOCK_FULL * filled, fill_color) + C(BLOCK_DASH * empty, empty_color)


# ── Box helpers ───────────────────────────────────────────────────────────────

def box_top(w: int, title: str = "", title_color: str = "1;37") -> str:
    inner = w - 2
    if title:
        t_len = len(title) + 2
        left_pad = 2
        right_pad = max(0, inner - left_pad - t_len)
        return f"{TL}{H * left_pad} {C(title, title_color)} {H * right_pad}{TR}"
    return f"{TL}{H * inner}{TR}"


def box_bot(w: int) -> str:
    return f"{BL}{H * (w - 2)}{BR}"


def box_mid(w: int) -> str:
    return f"{LT}{H * (w - 2)}{RT}"


def box_line(content: str, w: int) -> str:
    pad = max(0, w - 2 - visible_len(content))
    return f"{V}{content}{' ' * pad}{V}"


# ── Color thresholds ──────────────────────────────────────────────────────────

def temp_color(t: float) -> str:
    if t > 85: return "91"
    if t > 70: return "93"
    if t > 50: return "33"
    return "32"


def load_color(p: float) -> str:
    if p > 80: return "91"
    if p > 50: return "93"
    return "32"


def ram_color(p: float) -> str:
    if p > 80: return "91"
    if p > 60: return "93"
    return "36"


# ── Format helpers ────────────────────────────────────────────────────────────

def fmt_speed(bps: float) -> str:
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f} MiB/s"
    if bps >= 1024:
        return f"{bps / 1024:.1f} KiB/s"
    return f"{bps:.0f} B/s"


def fmt_bytes(b: float) -> str:
    if b >= 1024 ** 3:
        return f"{b / 1024 ** 3:.1f} GiB"
    if b >= 1024 ** 2:
        return f"{b / 1024 ** 2:.1f} MiB"
    if b >= 1024:
        return f"{b / 1024:.1f} KiB"
    return f"{b:.0f} B"


def fmt_uptime(seconds: float) -> str:
    d = int(seconds // 86400)
    h = int((seconds % 86400) // 3600)
    m = int((seconds % 3600) // 60)
    return f"{d}d {h}h {m}m" if d > 0 else f"{h}h {m}m"


# ── Data collection ───────────────────────────────────────────────────────────

def read_proc_stat() -> Tuple[List[int], List[List[int]]]:
    total: List[int] = []
    cores: List[List[int]] = []
    try:
        with open("/proc/stat", "r") as f:
            for line in f:
                if line.startswith("cpu "):
                    total = [int(x) for x in line.split()[1:]]
                elif line.startswith("cpu") and len(line) > 3 and line[3].isdigit():
                    cores.append([int(x) for x in line.split()[1:]])
                else:
                    break
    except Exception:
        pass
    return total, cores


def cpu_pct_from_fields(prev: List[int], cur: List[int]) -> float:
    if not prev or not cur:
        return 0.0
    total_prev = sum(prev)
    total_cur = sum(cur)
    idle_prev = prev[3] + (prev[4] if len(prev) > 4 else 0)
    idle_cur = cur[3] + (cur[4] if len(cur) > 4 else 0)
    total_delta = total_cur - total_prev
    if total_delta <= 0:
        return 0.0
    busy = max(total_delta - (idle_cur - idle_prev), 0)
    return busy * 100.0 / total_delta


def read_meminfo() -> Dict[str, int]:
    out: Dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r") as f:
            for line in f:
                k, _, rest = line.partition(":")
                out[k] = int(rest.strip().split()[0])  # value is in kB
    except Exception:
        pass
    return out


def get_cpu_name() -> str:
    try:
        with open("/proc/cpuinfo", "r") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return "Unknown CPU"


def read_uptime() -> float:
    try:
        with open("/proc/uptime", "r") as f:
            return float(f.readline().split()[0])
    except Exception:
        return 0.0


_SKIP_FS = {
    "tmpfs", "proc", "sysfs", "devtmpfs", "devpts", "cgroup", "cgroup2",
    "overlay", "squashfs", "mqueue", "pstore", "tracefs", "autofs",
    "ramfs", "binfmt_misc", "configfs", "debugfs", "fusectl", "hugetlbfs",
    "rpc_pipefs", "securityfs", "fuse.snapfuse", "fuse.gvfsd-fuse",
    "fuse.portal", "nsfs", "bpf", "selinuxfs",
}


def read_disks() -> List[Dict[str, float]]:
    seen_devs = set()
    seen_mps = set()
    mounts: List[Dict[str, float]] = []
    try:
        with open("/proc/mounts", "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                dev, mp, fs = parts[0], parts[1], parts[2]
                if fs in _SKIP_FS:
                    continue
                if dev in seen_devs or mp in seen_mps:
                    continue
                try:
                    st = os.statvfs(mp)
                except OSError:
                    continue
                total = st.f_blocks * st.f_frsize
                free = st.f_bavail * st.f_frsize
                used = max(total - free, 0)
                if total < 1024 ** 3:  # skip < 1 GiB (boot, efi, etc.)
                    continue
                seen_devs.add(dev)
                seen_mps.add(mp)
                pct = (used * 100.0 / total) if total else 0.0
                mounts.append({
                    "drive": mp,
                    "percent": pct,
                    "used_gb": used / (1024 ** 3),
                    "total_gb": total / (1024 ** 3),
                })
    except Exception:
        pass
    return mounts


def read_net_dev() -> Tuple[int, int]:
    rx = tx = 0
    try:
        with open("/proc/net/dev", "r") as f:
            for line in f.readlines()[2:]:
                if ":" not in line:
                    continue
                iface, _, data = line.partition(":")
                iface = iface.strip()
                if iface == "lo" or iface.startswith(("docker", "br-", "veth", "tailscale")):
                    continue
                cols = data.split()
                if len(cols) < 16:
                    continue
                rx += int(cols[0])
                tx += int(cols[8])
    except Exception:
        pass
    return rx, tx


def get_battery() -> Optional[Dict[str, object]]:
    base = "/sys/class/power_supply"
    if not os.path.isdir(base):
        return None
    try:
        for name in os.listdir(base):
            if not name.startswith("BAT"):
                continue
            try:
                with open(os.path.join(base, name, "capacity")) as f:
                    cap = int(f.read().strip())
                with open(os.path.join(base, name, "status")) as f:
                    status = f.read().strip()
                power_w: Optional[float] = None
                pn = os.path.join(base, name, "power_now")
                if os.path.exists(pn):
                    try:
                        with open(pn) as f:
                            power_w = abs(int(f.read().strip())) / 1_000_000.0
                    except Exception:
                        pass
                return {"capacity": cap, "status": status, "power_w": power_w}
            except Exception:
                continue
    except Exception:
        pass
    return None


def get_gpu_nvidia() -> Optional[Dict[str, object]]:
    if shutil.which("nvidia-smi") is None:
        return None
    query = "name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,clocks.current.graphics,clocks.current.memory"
    try:
        r = subprocess.run(
            ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except Exception:
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    parts = [p.strip() for p in r.stdout.strip().splitlines()[0].split(",")]
    if len(parts) < 6:
        return None

    def f(s: str) -> Optional[float]:
        try:
            return float(s)
        except ValueError:
            return None

    return {
        "name": parts[0],
        "usage_pct": f(parts[1]) or 0.0,
        "vram_used": f(parts[2]) or 0.0,
        "vram_total": f(parts[3]) or 0.0,
        "temp_c": f(parts[4]) or 0.0,
        "power_w": f(parts[5]) or 0.0,
        "clock_core": f(parts[6]) if len(parts) > 6 else None,
        "clock_mem": f(parts[7]) if len(parts) > 7 else None,
    }


def get_sensors_data() -> Dict[str, Dict[str, float]]:
    out: Dict[str, Dict[str, float]] = {"temps": {}, "voltages": {}, "fans": {}, "powers": {}}
    if shutil.which("sensors") is None:
        return out
    try:
        r = subprocess.run(["sensors", "-j"], capture_output=True, text=True, timeout=2, check=False)
        if r.returncode != 0 or not r.stdout.strip():
            return out
        payload = json.loads(r.stdout)
    except Exception:
        return out
    if not isinstance(payload, dict):
        return out

    for chip, body in payload.items():
        if not isinstance(body, dict):
            continue
        for block_name, block in body.items():
            if not isinstance(block, dict):
                continue
            block_l = block_name.lower()
            for key, val in block.items():
                if not isinstance(val, (int, float)) or not key.lower().endswith("_input"):
                    continue
                fv = float(val)
                label = f"{chip}/{block_name}"
                if block_l.startswith("temp"):
                    if -40 < fv < 200:
                        out["temps"][label] = round(fv, 1)
                elif block_l.startswith("in") or "vcore" in block_l:
                    if 0 < fv < 20:
                        out["voltages"][label] = round(fv, 3)
                elif block_l.startswith("fan"):
                    if fv > 0:
                        out["fans"][label] = round(fv, 0)
                elif block_l.startswith("power") or "pwr" in block_l:
                    out["powers"][label] = round(fv, 1)
    return out


def get_cpu_temp(sensors: Dict[str, Dict[str, float]]) -> Optional[float]:
    candidates: List[Tuple[int, float]] = []
    for label, val in sensors["temps"].items():
        ll = label.lower()
        if "package" in ll or "tctl" in ll or "tdie" in ll:
            candidates.append((0, val))
        elif "coretemp" in ll or ("core" in ll and "gpu" not in ll):
            candidates.append((1, val))
        elif "cpu" in ll or "k10temp" in ll:
            candidates.append((2, val))
    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]
    base = "/sys/class/thermal"
    if not os.path.isdir(base):
        return None
    temps: List[float] = []
    try:
        for name in os.listdir(base):
            if not name.startswith("thermal_zone"):
                continue
            try:
                with open(os.path.join(base, name, "temp")) as f:
                    val = float(f.read().strip())
                c = val / 1000.0 if val > 1000 else val
                tp = os.path.join(base, name, "type")
                zt = ""
                if os.path.exists(tp):
                    with open(tp) as f:
                        zt = f.read().strip().lower()
                if any(x in zt for x in ("cpu", "pkg", "x86", "soc", "tctl")):
                    temps.append(c)
            except Exception:
                continue
    except Exception:
        pass
    return max(temps) if temps else None


# ── Top processes (CPU% across all cores, like PowerShell) ────────────────────

class ProcTracker:
    def __init__(self) -> None:
        self.prev: Dict[int, int] = {}
        self.prev_total: int = 0

    def top(self, n: int, total_fields_now: List[int]) -> List[Dict[str, object]]:
        total_now = sum(total_fields_now) if total_fields_now else 0
        delta_total = max(total_now - self.prev_total, 1)
        new_snap: Dict[int, int] = {}
        items: List[Dict[str, object]] = []

        try:
            entries = os.listdir("/proc")
        except OSError:
            return []

        for d in entries:
            if not d.isdigit():
                continue
            pid = int(d)
            try:
                with open(f"/proc/{pid}/stat", "r") as f:
                    stat = f.read()
                rp = stat.rfind(")")
                comm = stat[stat.find("(") + 1:rp]
                rest = stat[rp + 2:].split()
                ticks = int(rest[11]) + int(rest[12])  # utime + stime
                new_snap[pid] = ticks

                cpu_pct = 0.0
                if pid in self.prev and self.prev_total > 0:
                    cpu_pct = max(0.0, min(100.0, (ticks - self.prev[pid]) * 100.0 / delta_total * NCPU))

                ram_kb = 0
                try:
                    with open(f"/proc/{pid}/status", "r") as f:
                        for line in f:
                            if line.startswith("VmRSS:"):
                                ram_kb = int(line.split()[1])
                                break
                except Exception:
                    pass

                items.append({
                    "name": comm,
                    "pid": pid,
                    "cpu_pct": round(cpu_pct, 1),
                    "ram_mb": round(ram_kb / 1024.0, 0),
                })
            except Exception:
                continue

        self.prev = new_snap
        self.prev_total = total_now
        items.sort(key=lambda x: x["cpu_pct"], reverse=True)
        return items[:n]


# ── Render state ──────────────────────────────────────────────────────────────

class State:
    def __init__(self) -> None:
        self.cpu_hist: Deque[float] = deque(maxlen=HISTORY_SIZE)
        self.ram_hist: Deque[float] = deque(maxlen=HISTORY_SIZE)
        self.gpu_hist: Deque[float] = deque(maxlen=HISTORY_SIZE)
        self.net_down_hist: Deque[float] = deque(maxlen=HISTORY_SIZE)
        self.net_up_hist: Deque[float] = deque(maxlen=HISTORY_SIZE)
        self.prev_cpu_total: List[int] = []
        self.prev_cpu_cores: List[List[int]] = []
        self.prev_net: Optional[Tuple[int, int]] = None
        self.prev_net_t: Optional[float] = None
        self.cpu_name: str = get_cpu_name()
        self.proc = ProcTracker()


# ── Frame builder ─────────────────────────────────────────────────────────────

def build_screen(state: State) -> str:
    try:
        size = shutil.get_terminal_size((120, 40))
        tw = size.columns
    except Exception:
        tw = 120
    if tw < 60:
        tw = 120

    # Collect
    total_fields, core_fields = read_proc_stat()
    cpu_pct = cpu_pct_from_fields(state.prev_cpu_total, total_fields)
    core_pcts: List[float] = []
    if state.prev_cpu_cores and len(state.prev_cpu_cores) == len(core_fields):
        for prev, cur in zip(state.prev_cpu_cores, core_fields):
            core_pcts.append(cpu_pct_from_fields(prev, cur))

    mem = read_meminfo()
    total_kb = mem.get("MemTotal", 0)
    avail_kb = mem.get("MemAvailable", 0)
    used_kb = max(total_kb - avail_kb, 0)
    ram_pct = (used_kb * 100.0 / total_kb) if total_kb else 0.0
    ram_used_gb = used_kb / (1024 * 1024)
    ram_total_gb = total_kb / (1024 * 1024)

    disks = read_disks()
    gpu = get_gpu_nvidia()
    sensors = get_sensors_data()
    cpu_temp = get_cpu_temp(sensors)
    battery = get_battery()
    uptime_str = fmt_uptime(read_uptime())

    rx, tx = read_net_dev()
    now = time.time()
    down_bps = up_bps = 0.0
    if state.prev_net is not None and state.prev_net_t is not None:
        elapsed = max(now - state.prev_net_t, 1e-6)
        down_bps = max((rx - state.prev_net[0]) / elapsed, 0.0)
        up_bps = max((tx - state.prev_net[1]) / elapsed, 0.0)
    state.prev_net = (rx, tx)
    state.prev_net_t = now

    top_proc = state.proc.top(5, total_fields)

    state.prev_cpu_total = total_fields
    state.prev_cpu_cores = core_fields

    state.cpu_hist.append(cpu_pct)
    state.ram_hist.append(ram_pct)
    state.gpu_hist.append(gpu["usage_pct"] if gpu else 0.0)
    state.net_down_hist.append(down_bps)
    state.net_up_hist.append(up_bps)

    # Layout
    left_w = max(40, int(tw * 0.55))
    right_w = max(30, tw - left_w - 1)
    graph_w = left_w - 4
    graph_h = 4

    parts: List[str] = [f"{ESC}[H"]

    # Header
    ts = datetime.now().strftime("%H:%M:%S")
    src_tag = C("LIN", "1;32")
    cpu_short = state.cpu_name[:50]
    header = (
        f" {C('LINUX MONITOR', '1;36')} {H * 2} {src_tag} {H * 2} "
        f"{C(ts, '97')} {H * 2} {C(f'up {uptime_str}', '90')} {H * 2} {C(cpu_short, '90')}"
    )
    parts.append(header)

    left_lines: List[str] = []
    right_lines: List[str] = []

    # ── LEFT: CPU box ──
    cpu_col = load_color(cpu_pct)
    left_lines.append(box_top(left_w, f"CPU {cpu_pct:.0f}%", cpu_col))
    left_lines.append(box_line(f" {progress_bar(cpu_pct, left_w - 6, cpu_col, '90')} ", left_w))
    for row in braille_graph(state.cpu_hist, graph_w, graph_h, 100, "1;32"):
        left_lines.append(box_line(f" {row}", left_w))

    if len(state.cpu_hist) > 3:
        arr = list(state.cpu_hist)
        cmin, cmax = min(arr), max(arr)
        crange = cmax - cmin
        if crange < 10:
            cmin = max(0.0, cmin - 5); cmax = min(100.0, cmax + 5); crange = cmax - cmin
        if crange > 0.5:
            scaled = [v - cmin for v in arr]
            zg = braille_graph(scaled, graph_w, 2, crange, "32")
            zoom_lbl = f" {C('[', '90')}{C(f'{cmin:.0f}%', '90')}{C('-', '90')}{C(f'{cmax:.0f}%', '90')}{C(' zoom]', '90')}"
            left_lines.append(box_line(zoom_lbl, left_w))
            for row in zg:
                left_lines.append(box_line(f" {row}", left_w))

    # Per-thread compact grid
    if core_pcts:
        line_chars = 0
        cur = ""
        clines: List[str] = []
        for i, p in enumerate(core_pcts):
            cc = load_color(p)
            piece = f" {C(f'T{i}', '90')}:{C(f'{p:>3.0f}%', cc)}"
            vis = len(f"T{i}:{int(p):>3}%") + 1
            if line_chars + vis > left_w - 4 and cur:
                clines.append(cur)
                cur = piece
                line_chars = vis
            else:
                cur += piece
                line_chars += vis
        if cur:
            clines.append(cur)
        for cl in clines:
            left_lines.append(box_line(cl, left_w))
    left_lines.append(box_bot(left_w))

    # ── LEFT: RAM box ──
    rcol = ram_color(ram_pct)
    ram_lbl = f"RAM {ram_pct:.1f}%  {ram_used_gb:.1f}/{ram_total_gb:.1f} GiB"
    left_lines.append(box_top(left_w, ram_lbl, rcol))
    left_lines.append(box_line(f" {progress_bar(ram_pct, left_w - 6, rcol, '90')} ", left_w))
    for row in braille_graph(state.ram_hist, graph_w, graph_h, 100, "1;36"):
        left_lines.append(box_line(f" {row}", left_w))

    if len(state.ram_hist) > 3:
        arr = list(state.ram_hist)
        rmin, rmax = min(arr), max(arr)
        rrange = rmax - rmin
        if rrange < 10:
            rmin = max(0.0, rmin - 5); rmax = min(100.0, rmax + 5); rrange = rmax - rmin
        if rrange > 0.5:
            scaled = [v - rmin for v in arr]
            zg = braille_graph(scaled, graph_w, 2, rrange, "36")
            zoom_lbl = f" {C('[', '90')}{C(f'{rmin:.0f}%', '90')}{C('-', '90')}{C(f'{rmax:.0f}%', '90')}{C(' zoom]', '90')}"
            left_lines.append(box_line(zoom_lbl, left_w))
            for row in zg:
                left_lines.append(box_line(f" {row}", left_w))
    left_lines.append(box_bot(left_w))

    # ── LEFT: STORAGE box ──
    left_lines.append(box_top(left_w, "STORAGE", "35"))
    if disks:
        for d in disks[:5]:
            dpct = float(d["percent"])
            dcol = "91" if dpct > 90 else ("93" if dpct > 75 else "35")
            mp = str(d["drive"])
            mp_short = mp if len(mp) <= 14 else "…" + mp[-13:]
            pct_str = f"{dpct:.0f}%"
            ug = f"{d['used_gb']:.0f}/{d['total_gb']:.0f}G"
            line = f" {C(pad_right(mp_short, 14), '1;37')} {progress_bar(dpct, 18, dcol, '90')} {C(pct_str, dcol)} {ug}"
            left_lines.append(box_line(line, left_w))
    else:
        left_lines.append(box_line(f" {C('No disks detected', '90')}", left_w))
    left_lines.append(box_bot(left_w))

    # ── LEFT: PROCESSES box ──
    left_lines.append(box_top(left_w, "PROCESSES", "97"))
    hdr = f" {C(pad_right('Name', 22), '1;37')}{C(pad_right('PID', 8), '1;37')}{C(pad_right('CPU%', 8), '1;37')}{C('RAM', '1;37')}"
    left_lines.append(box_line(hdr, left_w))
    if top_proc:
        for tp in top_proc:
            n = str(tp["name"])[:20]
            cp = float(tp["cpu_pct"])
            cpc = "91" if cp > 50 else ("93" if cp > 20 else "32")
            cpu_str = f"{cp:.1f}%"
            ram_str = f"{int(tp['ram_mb'])} MB"
            line = f" {pad_right(n, 22)}{pad_right(str(tp['pid']), 8)}{C(pad_right(cpu_str, 8), cpc)}{C(ram_str, '36')}"
            left_lines.append(box_line(line, left_w))
    else:
        left_lines.append(box_line(f" {C('Collecting...', '90')}", left_w))
    left_lines.append(box_bot(left_w))

    # ── RIGHT: GPU box ──
    rgw = right_w - 4
    rgh = 3
    if gpu:
        gcol = load_color(float(gpu["usage_pct"]))
        right_lines.append(box_top(right_w, f"GPU {float(gpu['usage_pct']):.0f}%", gcol))
        right_lines.append(box_line(f" {C(str(gpu['name'])[:right_w - 4], '97')}", right_w))
        right_lines.append(box_line(f" {progress_bar(float(gpu['usage_pct']), right_w - 6, gcol, '90')} ", right_w))
        for row in braille_graph(state.gpu_hist, rgw, rgh, 100, "1;33"):
            right_lines.append(box_line(f" {row}", right_w))
        vt = float(gpu["vram_total"])
        vu = float(gpu["vram_used"])
        vram_pct = (vu / vt * 100) if vt else 0.0
        vbar = progress_bar(vram_pct, 15, "96", "90")
        right_lines.append(box_line(f" VRAM {vbar} {int(vu)}/{int(vt)}M", right_w))
        gtemp = float(gpu["temp_c"])
        gpw = float(gpu["power_w"])
        info = f" {C(f'{gtemp:.0f}{DEG}C', temp_color(gtemp))}"
        if gpw > 0:
            pw_str = f"{gpw:.0f}W"
            info += f"  {C(pw_str, '97')}"
        if gpu["clock_core"] is not None:
            clk_str = f"{int(float(gpu['clock_core']))}MHz"
            info += f"  {C(clk_str, '90')}"
        right_lines.append(box_line(info, right_w))
        right_lines.append(box_bot(right_w))
    else:
        right_lines.append(box_top(right_w, "GPU", "93"))
        right_lines.append(box_line(f" {C('No NVIDIA GPU detected', '90')}", right_w))
        right_lines.append(box_bot(right_w))

    # ── RIGHT: NETWORK box ──
    right_lines.append(box_top(right_w, "NETWORK", "34"))
    nl = (
        f" {C(ARROW_DN, '32')} Down: {C(fmt_speed(down_bps), '1;32')}  "
        f"{C(ARROW_UP, '31')} Up: {C(fmt_speed(up_bps), '1;31')}"
    )
    right_lines.append(box_line(nl, right_w))
    nmax = 1024.0
    for v in state.net_down_hist:
        if v > nmax: nmax = v
    for v in state.net_up_hist:
        if v > nmax: nmax = v
    nmax *= 1.1
    for row in braille_graph(state.net_down_hist, rgw, 2, nmax, "1;32"):
        right_lines.append(box_line(f" {row}", right_w))
    right_lines.append(box_mid(right_w))
    for row in braille_graph(state.net_up_hist, rgw, 2, nmax, "1;31"):
        right_lines.append(box_line(f" {row}", right_w))
    right_lines.append(box_line(f" Total: {C(ARROW_DN, '32')}{fmt_bytes(rx)}  {C(ARROW_UP, '31')}{fmt_bytes(tx)}", right_w))
    right_lines.append(box_bot(right_w))

    # ── RIGHT: TEMPERATURES box ──
    right_lines.append(box_top(right_w, "TEMPERATURES", "31"))
    shown = 0
    if cpu_temp is not None:
        right_lines.append(box_line(f" {C(pad_right('CPU Package', right_w - 12), '97')}{C(f'{cpu_temp:.1f}{DEG}C', temp_color(cpu_temp))}", right_w))
        shown += 1
    if gpu and float(gpu["temp_c"]) > 0:
        gt = float(gpu["temp_c"])
        right_lines.append(box_line(f" {C(pad_right('GPU Core', right_w - 12), '97')}{C(f'{gt:.1f}{DEG}C', temp_color(gt))}", right_w))
        shown += 1
    extra = 0
    for k in sorted(sensors["temps"].keys()):
        kl = k.lower()
        if "package" in kl or "tctl" in kl or "tdie" in kl:
            continue
        v = sensors["temps"][k]
        klabel = k if len(k) <= right_w - 14 else k[-(right_w - 14):]
        right_lines.append(box_line(f" {pad_right(klabel, right_w - 12)}{C(f'{v:.1f}{DEG}C', temp_color(v))}", right_w))
        extra += 1
        if extra >= 3:
            break
    if shown == 0 and extra == 0:
        right_lines.append(box_line(f" {C('No temp sensors detected', '90')}", right_w))
    right_lines.append(box_bot(right_w))

    # ── RIGHT: VOLTAGES box ──
    right_lines.append(box_top(right_w, "VOLTAGES", "33"))
    if sensors["voltages"]:
        for i, k in enumerate(sorted(sensors["voltages"].keys())):
            if i >= 4:
                break
            v = sensors["voltages"][k]
            klabel = k if len(k) <= right_w - 14 else k[-(right_w - 14):]
            right_lines.append(box_line(f" {pad_right(klabel, right_w - 12)}{C(f'{v:.3f}V', '33')}", right_w))
    else:
        right_lines.append(box_line(f" {C('N/A (install lm-sensors)', '90')}", right_w))
    right_lines.append(box_bot(right_w))

    # ── RIGHT: BATTERY (only if present) ──
    if battery:
        cap = int(battery["capacity"])
        bcol = "32" if cap > 50 else ("93" if cap > 20 else "91")
        right_lines.append(box_top(right_w, "BATTERY", bcol))
        right_lines.append(box_line(f" {progress_bar(cap, right_w - 12, bcol, '90')} {C(f'{cap}%', bcol)}", right_w))
        sl = f" {C(str(battery['status']), '97')}"
        if battery["power_w"]:
            bpw = float(battery["power_w"])
            bpw_str = f"{bpw:.1f}W"
            sl += f"  {C(bpw_str, '90')}"
        right_lines.append(box_line(sl, right_w))
        right_lines.append(box_bot(right_w))

    # ── RIGHT: FANS (if present) ──
    if sensors["fans"]:
        right_lines.append(box_top(right_w, "FANS", "96"))
        for i, k in enumerate(sorted(sensors["fans"].keys())):
            if i >= 3:
                break
            v = sensors["fans"][k]
            klabel = k if len(k) <= right_w - 14 else k[-(right_w - 14):]
            right_lines.append(box_line(f" {pad_right(klabel, right_w - 12)}{C(f'{int(v)}rpm', '96')}", right_w))
        right_lines.append(box_bot(right_w))

    # ── RIGHT: POWER (if present) ──
    if sensors["powers"]:
        right_lines.append(box_top(right_w, "POWER", "95"))
        for i, k in enumerate(sorted(sensors["powers"].keys())):
            if i >= 3:
                break
            v = sensors["powers"][k]
            klabel = k if len(k) <= right_w - 14 else k[-(right_w - 14):]
            right_lines.append(box_line(f" {pad_right(klabel, right_w - 12)}{C(f'{v:.1f}W', '95')}", right_w))
        right_lines.append(box_bot(right_w))

    # Merge columns
    max_lines = max(len(left_lines), len(right_lines))
    while len(left_lines) < max_lines:
        left_lines.append(" " * left_w)
    while len(right_lines) < max_lines:
        right_lines.append(" " * right_w)
    for i in range(max_lines):
        parts.append(f"{left_lines[i]} {right_lines[i]}")

    parts.append(f" {C('Ctrl+C to quit', '90')}  {C(H * 3, '90')}  {C('Source: /proc + /sys + nvidia-smi + lm-sensors', '90')}")
    parts.append(f"{ESC}[J")

    # Insert ESC[K (erase-to-end-of-line) before every newline so prior frame doesn't bleed through
    return "\n".join(parts).replace("\n", f"{ESC}[K\n")


# ── Main loop ─────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="btop-style real-time Linux system monitor.")
    parser.add_argument("--interval", type=float, default=1.0, help="Refresh interval in seconds")
    args = parser.parse_args()
    interval = max(0.2, args.interval)

    if not os.path.exists("/proc/stat"):
        sys.stderr.write("monitor.py requires Linux (/proc/stat not found).\n")
        sys.exit(1)

    state = State()
    state.prev_cpu_total, state.prev_cpu_cores = read_proc_stat()

    out = sys.stdout.buffer
    init_seq = f"{ESC}[?1049h{ESC}[?25l{ESC}[2J".encode()
    exit_seq = f"{ESC}[?25h{ESC}[?1049l".encode()

    out.write(init_seq)
    out.flush()

    def cleanup(*_args):
        try:
            out.write(exit_seq)
            out.flush()
        except Exception:
            pass
        sys.exit(0)

    signal.signal(signal.SIGINT, cleanup)
    signal.signal(signal.SIGTERM, cleanup)

    try:
        while True:
            frame = build_screen(state)
            out.write(frame.encode())
            out.flush()
            time.sleep(interval)
    finally:
        try:
            out.write(exit_seq)
            out.flush()
        except Exception:
            pass


if __name__ == "__main__":
    main()

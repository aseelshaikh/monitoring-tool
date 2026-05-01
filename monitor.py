#!/usr/bin/env python3
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Deque, Dict, List, Optional, Tuple


THEMES: Dict[str, Dict[str, str]] = {
    "classic": {
        "header": "1;36", "label": "1;37", "dim": "90",
        "cpu": "32", "ram": "36", "disk": "35", "io": "33",
        "temp": "31", "gpu": "93",
        "net_down": "32", "net_up": "31",
        "good": "32", "warn": "33", "bad": "31",
        "battery": "32",
    },
    "matrix": {
        "header": "1;32", "label": "1;32", "dim": "2;32",
        "cpu": "32", "ram": "92", "disk": "32", "io": "92",
        "temp": "32", "gpu": "92",
        "net_down": "32", "net_up": "92",
        "good": "32", "warn": "92", "bad": "1;32",
        "battery": "92",
    },
    "synthwave": {
        "header": "1;35", "label": "1;95", "dim": "90",
        "cpu": "95", "ram": "96", "disk": "35", "io": "96",
        "temp": "91", "gpu": "95",
        "net_down": "96", "net_up": "95",
        "good": "92", "warn": "93", "bad": "91",
        "battery": "96",
    },
    "nord": {
        "header": "1;94", "label": "1;97", "dim": "90",
        "cpu": "96", "ram": "94", "disk": "94", "io": "96",
        "temp": "91", "gpu": "94",
        "net_down": "96", "net_up": "94",
        "good": "32", "warn": "33", "bad": "31",
        "battery": "94",
    },
    "dracula": {
        "header": "1;95", "label": "1;97", "dim": "90",
        "cpu": "92", "ram": "96", "disk": "95", "io": "93",
        "temp": "91", "gpu": "95",
        "net_down": "92", "net_up": "95",
        "good": "92", "warn": "93", "bad": "91",
        "battery": "92",
    },
}


@dataclass
class GpuSnapshot:
    name: str
    utilization_percent: Optional[float]
    memory_used_mb: Optional[float]
    memory_total_mb: Optional[float]
    temperature_c: Optional[float]
    power_watts: Optional[float]


class History:
    def __init__(self, size: int = 90) -> None:
        self.cpu: Deque[float] = deque(maxlen=size)
        self.ram: Deque[float] = deque(maxlen=size)
        self.disk: Deque[float] = deque(maxlen=size)
        self.gpu: Deque[float] = deque(maxlen=size)
        self.cpu_temp: Deque[float] = deque(maxlen=size)
        self.net_down: Deque[float] = deque(maxlen=size)
        self.net_up: Deque[float] = deque(maxlen=size)
        self.tcp_conn: Deque[float] = deque(maxlen=size)


class Monitor:
    def __init__(self) -> None:
        self.history = History(size=90)
        self.last_cpu_total = 0
        self.last_cpu_idle = 0
        self.last_per_cpu: List[Tuple[int, int]] = []
        self.last_disk_bytes: Optional[Tuple[int, int]] = None
        self.last_disk_time: Optional[float] = None
        self.last_net_bytes: Optional[Tuple[int, int]] = None
        self.last_net_time: Optional[float] = None
        self.last_proc_cpu: Dict[int, Tuple[float, float]] = {}
        self.cpu_count: int = max(os.cpu_count() or 1, 1)
        self._prime_cpu()
        self._prime_per_cpu()

    def _prime_cpu(self) -> None:
        total, idle = self._read_cpu_times()
        self.last_cpu_total = total
        self.last_cpu_idle = idle

    def _read_cpu_times(self) -> Tuple[int, int]:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            first = f.readline().strip().split()
        values = [int(x) for x in first[1:]]
        idle = values[3] + values[4]
        total = sum(values)
        return total, idle

    def get_cpu_usage(self) -> float:
        total, idle = self._read_cpu_times()
        total_delta = total - self.last_cpu_total
        idle_delta = idle - self.last_cpu_idle
        self.last_cpu_total = total
        self.last_cpu_idle = idle
        if total_delta <= 0:
            return 0.0
        busy = max(total_delta - idle_delta, 0)
        return (busy * 100.0) / total_delta

    def _read_per_cpu_times(self) -> List[Tuple[int, int]]:
        result: List[Tuple[int, int]] = []
        with open("/proc/stat", "r", encoding="utf-8") as f:
            for line in f:
                if not line.startswith("cpu"):
                    break
                parts = line.split()
                tag = parts[0]
                if not (tag.startswith("cpu") and tag[3:].isdigit()):
                    continue
                values = [int(x) for x in parts[1:]]
                if len(values) < 5:
                    continue
                idle = values[3] + values[4]
                total = sum(values)
                result.append((total, idle))
        return result

    def _prime_per_cpu(self) -> None:
        self.last_per_cpu = self._read_per_cpu_times()

    def get_per_cpu_usage(self) -> List[float]:
        current = self._read_per_cpu_times()
        if not self.last_per_cpu or len(self.last_per_cpu) != len(current):
            self.last_per_cpu = current
            return [0.0] * len(current)
        out: List[float] = []
        for (cur_t, cur_i), (last_t, last_i) in zip(current, self.last_per_cpu):
            td = cur_t - last_t
            id_ = cur_i - last_i
            if td <= 0:
                out.append(0.0)
            else:
                busy = max(td - id_, 0)
                out.append(busy * 100.0 / td)
        self.last_per_cpu = current
        return out

    def get_ram_usage(self) -> Tuple[float, float, float]:
        mem: Dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                k, v = line.split(":", 1)
                mem[k] = int(v.strip().split()[0])
        total_kb = mem.get("MemTotal", 0)
        avail_kb = mem.get("MemAvailable", 0)
        used_kb = max(total_kb - avail_kb, 0)
        percent = (used_kb * 100.0 / total_kb) if total_kb else 0.0
        return percent, used_kb / (1024 * 1024), total_kb / (1024 * 1024)

    def get_disk_usage(self, mount_point: str = "/") -> Tuple[float, float, float]:
        st = os.statvfs(mount_point)
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = max(total - free, 0)
        percent = (used * 100.0 / total) if total else 0.0
        return percent, used / (1024**3), total / (1024**3)

    def get_disk_throughput_mb_s(self) -> Tuple[float, float]:
        now = time.time()
        try:
            with open("/proc/diskstats", "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return 0.0, 0.0

        read_sectors = 0
        write_sectors = 0
        for line in lines:
            parts = line.split()
            if len(parts) < 14:
                continue
            dev = parts[2]
            if dev.startswith(("loop", "ram", "sr")):
                continue
            read_sectors += int(parts[5])
            write_sectors += int(parts[9])

        read_bytes = read_sectors * 512
        write_bytes = write_sectors * 512
        current = (read_bytes, write_bytes)

        if self.last_disk_bytes is None or self.last_disk_time is None:
            self.last_disk_bytes = current
            self.last_disk_time = now
            return 0.0, 0.0

        elapsed = max(now - self.last_disk_time, 1e-6)
        read_rate = (current[0] - self.last_disk_bytes[0]) / elapsed / (1024**2)
        write_rate = (current[1] - self.last_disk_bytes[1]) / elapsed / (1024**2)
        self.last_disk_bytes = current
        self.last_disk_time = now
        return max(read_rate, 0.0), max(write_rate, 0.0)

    def get_cpu_temperature(self) -> Optional[float]:
        base = "/sys/class/thermal"
        if not os.path.isdir(base):
            return None

        temps: List[float] = []
        for name in os.listdir(base):
            if not name.startswith("thermal_zone"):
                continue
            temp_path = os.path.join(base, name, "temp")
            type_path = os.path.join(base, name, "type")
            try:
                with open(temp_path, "r", encoding="utf-8") as f:
                    raw = f.read().strip()
                val = float(raw)
                c = val / 1000.0 if val > 1000 else val
                zone_type = ""
                if os.path.exists(type_path):
                    with open(type_path, "r", encoding="utf-8") as f:
                        zone_type = f.read().strip().lower()
                if any(x in zone_type for x in ["cpu", "pkg", "x86", "soc", "tctl"]):
                    temps.append(c)
            except Exception:
                continue

        if not temps:
            return None
        return max(temps)

    def get_voltage_readings(self) -> Dict[str, float]:
        if shutil.which("sensors") is None:
            return {}

        try:
            result = subprocess.run(
                ["sensors", "-j"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except Exception:
            return {}

        if result.returncode != 0 or not result.stdout.strip():
            return {}

        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            return {}

        voltages: Dict[str, float] = {}

        def walk(node: object, path: List[str]) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    key_l = key.lower()
                    if isinstance(value, (int, float)):
                        if key_l.endswith("_input") or key_l.startswith("in") or "vcore" in key_l:
                            label = ".".join(path + [key]).replace("_input", "")
                            v = float(value)
                            if 0.0 < v < 20.0:
                                voltages[label] = v
                    walk(value, path + [key])

        walk(payload, [])
        return dict(sorted(voltages.items())[:8])

    def get_gpu_snapshot(self) -> Optional[GpuSnapshot]:
        if shutil.which("nvidia-smi") is None:
            return None
        query = (
            "name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw"
        )
        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    f"--query-gpu={query}",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except Exception:
            return None

        if result.returncode != 0 or not result.stdout.strip():
            return None

        first = result.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        if len(parts) < 6:
            return None

        def parse_float(s: str) -> Optional[float]:
            try:
                return float(s)
            except ValueError:
                return None

        return GpuSnapshot(
            name=parts[0],
            utilization_percent=parse_float(parts[1]),
            memory_used_mb=parse_float(parts[2]),
            memory_total_mb=parse_float(parts[3]),
            temperature_c=parse_float(parts[4]),
            power_watts=parse_float(parts[5]),
        )

    def _read_net_bytes(self) -> Tuple[int, int]:
        rx_total = tx_total = 0
        try:
            with open("/proc/net/dev", "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return 0, 0
        for line in lines[2:]:
            if ":" not in line:
                continue
            iface, data = line.split(":", 1)
            iface = iface.strip()
            if iface == "lo" or iface.startswith(("docker", "br-", "veth", "virbr")):
                continue
            parts = data.split()
            if len(parts) < 16:
                continue
            rx_total += int(parts[0])
            tx_total += int(parts[8])
        return rx_total, tx_total

    def get_network_rates(self) -> Tuple[float, float, int, int]:
        """Returns (down_bytes_per_sec, up_bytes_per_sec, total_rx_bytes, total_tx_bytes)."""
        now = time.time()
        rx, tx = self._read_net_bytes()
        if self.last_net_bytes is None or self.last_net_time is None:
            self.last_net_bytes = (rx, tx)
            self.last_net_time = now
            return 0.0, 0.0, rx, tx
        elapsed = max(now - self.last_net_time, 1e-6)
        down_bps = max((rx - self.last_net_bytes[0]) / elapsed, 0.0)
        up_bps = max((tx - self.last_net_bytes[1]) / elapsed, 0.0)
        self.last_net_bytes = (rx, tx)
        self.last_net_time = now
        return down_bps, up_bps, rx, tx

    def get_top_processes(self, n: int = 5) -> List[Dict[str, object]]:
        now = time.time()
        clk_tck = float(os.sysconf("SC_CLK_TCK") or 100)
        page_kib = float(os.sysconf("SC_PAGE_SIZE") or 4096) / 1024.0
        rows: List[Dict[str, object]] = []
        try:
            entries = os.listdir("/proc")
        except OSError:
            return rows
        seen_pids = set()
        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            seen_pids.add(pid)
            stat_path = f"/proc/{pid}/stat"
            try:
                with open(stat_path, "r", encoding="utf-8") as f:
                    stat = f.read()
                lparen = stat.find("(")
                rparen = stat.rfind(")")
                if lparen < 0 or rparen < 0:
                    continue
                comm = stat[lparen + 1:rparen]
                fields = stat[rparen + 2:].split()
                # After comm, fields[0] = state. utime=fields[11], stime=fields[12], rss=fields[21] (in pages).
                if len(fields) < 22:
                    continue
                utime = float(fields[11])
                stime = float(fields[12])
                cpu_seconds = (utime + stime) / clk_tck
                rss_kb = float(fields[21]) * page_kib
            except (OSError, ValueError, IndexError):
                continue
            cpu_pct = 0.0
            prev = self.last_proc_cpu.get(pid)
            if prev is not None:
                last_time, last_cpu = prev
                elapsed = now - last_time
                if elapsed > 0:
                    cpu_pct = max((cpu_seconds - last_cpu) / elapsed * 100.0, 0.0)
            self.last_proc_cpu[pid] = (now, cpu_seconds)
            rows.append({"pid": pid, "name": comm, "cpu": cpu_pct, "rss_kb": rss_kb})
        # GC stale entries to keep dict bounded
        self.last_proc_cpu = {k: v for k, v in self.last_proc_cpu.items() if k in seen_pids}
        rows.sort(key=lambda r: float(r["cpu"]), reverse=True)
        return rows[:n]

    def get_tcp_established_count(self) -> int:
        count = 0
        for path in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for line in f.readlines()[1:]:
                        parts = line.split()
                        if len(parts) >= 4 and parts[3] == "01":
                            count += 1
            except OSError:
                continue
        return count

    def get_listening_ports(self, n: int = 8) -> List[Dict[str, str]]:
        ss = shutil.which("ss")
        if ss is None:
            return []
        try:
            result = subprocess.run(
                [ss, "-tunlpH"],
                capture_output=True, text=True, timeout=2, check=False,
            )
        except Exception:
            return []
        if result.returncode != 0:
            return []

        import re as _re
        rows: List[Dict[str, str]] = []
        seen = set()
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            proto = parts[0]
            local_addr = parts[4]
            proc_field = " ".join(parts[6:]) if len(parts) > 6 else ""
            port = local_addr.rsplit(":", 1)[-1]
            proc_name = ""
            pid = ""
            m = _re.search(r'\(\("([^"]+)",pid=(\d+)', proc_field)
            if m:
                proc_name = m.group(1)
                pid = m.group(2)
            key = (proto, port)
            if key in seen:
                continue
            seen.add(key)
            rows.append({"proto": proto, "port": port, "proc": proc_name, "pid": pid})
        return rows[:n]

    def get_battery_info(self) -> Optional[Dict[str, object]]:
        base = "/sys/class/power_supply"
        if not os.path.isdir(base):
            return None
        for name in sorted(os.listdir(base)):
            if not name.startswith("BAT"):
                continue
            bdir = os.path.join(base, name)
            try:
                with open(os.path.join(bdir, "capacity"), "r", encoding="utf-8") as f:
                    pct = int(f.read().strip())
                status = "Unknown"
                status_path = os.path.join(bdir, "status")
                if os.path.exists(status_path):
                    with open(status_path, "r", encoding="utf-8") as f:
                        status = f.read().strip()
                power_w: Optional[float] = None
                power_path = os.path.join(bdir, "power_now")
                if os.path.exists(power_path):
                    try:
                        with open(power_path, "r", encoding="utf-8") as f:
                            power_w = int(f.read().strip()) / 1_000_000.0
                    except Exception:
                        power_w = None
                return {"name": name, "percent": pct, "status": status, "power_w": power_w}
            except OSError:
                continue
        return None


def sparkline(values: Deque[float], width: int = 54, max_value: float = 100.0) -> str:
    bars = " .:-=+*#%@"
    if not values:
        return " " * width

    points = list(values)
    if len(points) > width:
        points = points[-width:]
    else:
        points = [points[0]] * (width - len(points)) + points

    out = []
    for v in points:
        norm = 0.0 if max_value <= 0 else max(0.0, min(v / max_value, 1.0))
        idx = int(norm * (len(bars) - 1))
        out.append(bars[idx])
    return "".join(out)


def braille_graph(values: Deque[float], width: int, height: int, max_value: float) -> List[str]:
    """Render values as a multi-row braille graph. Returns `height` lines of length `width`.
    Each char encodes a 2-col x 4-row dot grid (Unicode U+2800..U+28FF).
    """
    l_dots = (0x40, 0x04, 0x02, 0x01)  # left col, bottom -> top
    r_dots = (0x80, 0x20, 0x10, 0x08)  # right col, bottom -> top
    total_dot_rows = height * 4
    data_w = width * 2

    pts = list(values)
    if len(pts) >= data_w:
        pts = pts[-data_w:]
    else:
        pts = [0.0] * (data_w - len(pts)) + pts

    fill_h = [0] * data_w
    if max_value > 0:
        for i, v in enumerate(pts):
            if v <= 0:
                continue
            norm = max(0.0, min(v / max_value, 1.0))
            fill_h[i] = max(1, round(norm * total_dot_rows))

    rows: List[str] = []
    for r in range(height):
        base = (height - 1 - r) * 4
        chars: List[str] = []
        for c in range(width):
            b = 0x2800
            lh = fill_h[c * 2]
            rh = fill_h[c * 2 + 1]
            for k in range(4):
                if base + k < lh:
                    b |= l_dots[k]
                if base + k < rh:
                    b |= r_dots[k]
            chars.append(chr(b))
        rows.append("".join(chars))
    return rows


def color(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m"


def metric_row(name: str, value: str, graph: str, color_code: str) -> str:
    return f"{name:<10} {value:<30} {color(graph, color_code)}"


def format_bytes_per_sec(b: float) -> str:
    units = ("B/s", "KiB/s", "MiB/s", "GiB/s")
    i = 0
    v = b
    while v >= 1024 and i < len(units) - 1:
        v /= 1024
        i += 1
    return f"{v:6.1f} {units[i]}"


def format_bytes(b: float) -> str:
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    i = 0
    v = b
    while v >= 1024 and i < len(units) - 1:
        v /= 1024
        i += 1
    return f"{v:.1f} {units[i]}"


def format_kb(kb: float) -> str:
    if kb < 1024:
        return f"{kb:.0f} KiB"
    if kb < 1024 * 1024:
        return f"{kb/1024:.1f} MiB"
    return f"{kb/1024/1024:.2f} GiB"


def _per_cpu_color(pct: float, theme: Dict[str, str]) -> str:
    if pct >= 80:
        return theme["bad"]
    if pct >= 50:
        return theme["warn"]
    return theme["good"]


def status_light(label: str, value: Optional[float], warn: float, crit: float, theme: Dict[str, str]) -> str:
    if value is None:
        return f"{color('●', theme['dim'])} {color(label, theme['dim'])}"
    if value >= crit:
        c = theme["bad"]
    elif value >= warn:
        c = theme["warn"]
    else:
        c = theme["good"]
    return f"{color('●', c)} {label}"


def render_dashboard(monitor: Monitor, mount_point: str, theme: Dict[str, str]) -> str:
    cpu = monitor.get_cpu_usage()
    per_cpu = monitor.get_per_cpu_usage()
    ram_percent, ram_used, ram_total = monitor.get_ram_usage()
    disk_percent, disk_used, disk_total = monitor.get_disk_usage(mount_point)
    read_mb_s, write_mb_s = monitor.get_disk_throughput_mb_s()
    cpu_temp = monitor.get_cpu_temperature()
    gpu = monitor.get_gpu_snapshot()
    voltages = monitor.get_voltage_readings()
    battery = monitor.get_battery_info()
    down_bps, up_bps, rx_total, tx_total = monitor.get_network_rates()
    top_procs = monitor.get_top_processes(n=5)
    tcp_count = monitor.get_tcp_established_count()
    listeners = monitor.get_listening_ports(n=8)

    monitor.history.cpu.append(cpu)
    monitor.history.ram.append(ram_percent)
    monitor.history.disk.append(disk_percent)
    monitor.history.cpu_temp.append(cpu_temp if cpu_temp is not None else 0.0)
    monitor.history.gpu.append(gpu.utilization_percent if gpu and gpu.utilization_percent is not None else 0.0)
    monitor.history.net_down.append(down_bps)
    monitor.history.net_up.append(up_bps)
    monitor.history.tcp_conn.append(float(tcp_count))

    graph_w = 54
    graph_h = 3

    lines: List[str] = []
    lines.append(color(" MONITORING TOOL  |  CPU RAM DISK GPU NET TEMP VOLTAGES PROCS PORTS ", theme["header"]))
    lines.append(color(f" Updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ", theme["dim"]))

    # ── Status lights ──
    lights = [
        status_light("CPU", cpu, 60, 85, theme),
        status_light("RAM", ram_percent, 70, 90, theme),
        status_light("DISK", disk_percent, 80, 95, theme),
        status_light("TEMP", cpu_temp, 70, 85, theme),
        status_light("GPU", gpu.utilization_percent if gpu else None, 60, 85, theme),
        status_light("NET", (down_bps + up_bps) / (1024 * 1024), 50, 200, theme),  # warn at 50 MiB/s, crit 200
        status_light("CONN", float(tcp_count), 200, 1000, theme),
    ]
    lines.append(" " + "   ".join(lights))
    lines.append("=" * 110)

    # ── CPU panel: total + braille graph + per-thread bars ──
    lines.append(metric_row("CPU", f"{cpu:5.1f}%", sparkline(monitor.history.cpu, max_value=100), theme["cpu"]))
    for row in braille_graph(monitor.history.cpu, graph_w, graph_h, 100.0):
        lines.append(" " * 11 + " " * 31 + color(row, theme["cpu"]))
    if per_cpu:
        chunks: List[str] = []
        for i, p in enumerate(per_cpu):
            chunks.append(f"T{i}:" + color(f"{p:4.0f}%", _per_cpu_color(p, theme)))
        # Wrap to ~6 entries per row
        per_row = 6
        for start in range(0, len(chunks), per_row):
            lines.append("           " + "  ".join(chunks[start:start + per_row]))

    # ── RAM ──
    lines.append(
        metric_row(
            "RAM",
            f"{ram_percent:5.1f}% ({ram_used:.1f}/{ram_total:.1f} GiB)",
            sparkline(monitor.history.ram, max_value=100),
            theme["ram"],
        )
    )
    for row in braille_graph(monitor.history.ram, graph_w, 2, 100.0):
        lines.append(" " * 11 + " " * 31 + color(row, theme["ram"]))

    # ── DISK ──
    lines.append(
        metric_row(
            "DISK",
            f"{disk_percent:5.1f}% ({disk_used:.1f}/{disk_total:.1f} GiB)",
            sparkline(monitor.history.disk, max_value=100),
            theme["disk"],
        )
    )
    lines.append(
        metric_row(
            "DISK I/O",
            f"R {read_mb_s:6.1f} MiB/s | W {write_mb_s:6.1f} MiB/s",
            sparkline(monitor.history.disk, max_value=100),
            theme["io"],
        )
    )
    lines.append(
        metric_row(
            "CPU TEMP",
            f"{cpu_temp:.1f} C" if cpu_temp is not None else "N/A",
            sparkline(monitor.history.cpu_temp, max_value=110),
            theme["temp"],
        )
    )

    if battery is not None:
        pct = int(battery["percent"])
        status = str(battery["status"])
        bat_str = f"{pct:3d}% {status}"
        if battery.get("power_w") is not None:
            bat_str += f" ({battery['power_w']:.1f} W)"
        if pct < 20:
            bat_color = theme["bad"]
        elif pct < 50:
            bat_color = theme["warn"]
        else:
            bat_color = theme["battery"]
        lines.append(metric_row("BATTERY", bat_str, "", bat_color))

    # ── NETWORK panel ──
    lines.append("-" * 110)
    lines.append(color(" NETWORK ", theme["label"]))
    conn_max = max(list(monitor.history.tcp_conn) + [10.0])
    conn_spark = sparkline(monitor.history.tcp_conn, width=24, max_value=conn_max)
    lines.append(
        f"  {color('▼', theme['net_down'])} Down: {color(format_bytes_per_sec(down_bps), theme['net_down'])}   "
        f"{color('▲', theme['net_up'])} Up:   {color(format_bytes_per_sec(up_bps), theme['net_up'])}   "
        f"{color('TCP est.', theme['label'])}: {color(f'{tcp_count:>4}', theme['gpu'])} "
        f"{color(conn_spark, theme['gpu'])}"
    )
    lines.append(
        f"  {color('Σ', theme['dim'])} {color(format_bytes(rx_total), theme['dim'])} ↓ / "
        f"{color(format_bytes(tx_total), theme['dim'])} ↑"
    )
    # Auto-scale net graphs to current peak
    net_max = max(list(monitor.history.net_down) + list(monitor.history.net_up) + [1024.0])
    for row in braille_graph(monitor.history.net_down, graph_w, 2, net_max):
        lines.append("    " + color(row, theme["net_down"]))
    for row in braille_graph(monitor.history.net_up, graph_w, 2, net_max):
        lines.append("    " + color(row, theme["net_up"]))

    # ── GPU ──
    lines.append("-" * 110)
    lines.append(color(" GPU ", theme["label"]))
    if gpu:
        lines.append(f"Name: {gpu.name}")
        lines.append(f"Usage: {gpu.utilization_percent:.1f}%")
        if gpu.memory_used_mb is not None and gpu.memory_total_mb is not None:
            lines.append(f"VRAM: {gpu.memory_used_mb:.0f}/{gpu.memory_total_mb:.0f} MiB")
        lines.append(f"Temp: {gpu.temperature_c:.1f} C" if gpu.temperature_c is not None else "Temp: N/A")
        lines.append(f"Power: {gpu.power_watts:.1f} W" if gpu.power_watts is not None else "Power: N/A")
        for row in braille_graph(monitor.history.gpu, graph_w, 2, 100.0):
            lines.append("  " + color(row, theme["gpu"]))
    else:
        lines.append("N/A (requires NVIDIA GPU + nvidia-smi)")

    # ── PROCESSES ──
    lines.append("-" * 110)
    lines.append(color(" PROCESSES (top by CPU) ", theme["label"]))
    lines.append(
        color(f"  {'NAME':<24}{'PID':>8}  {'CPU%':>6}  {'RAM':>10}", theme["dim"])
    )
    if top_procs:
        for p in top_procs:
            name = str(p["name"])[:24]
            pid = int(p["pid"])
            cpu_pct = float(p["cpu"])
            rss_kb = float(p["rss_kb"])
            cpu_clr = _per_cpu_color(cpu_pct, theme)
            lines.append(
                f"  {name:<24}{pid:>8}  "
                f"{color(f'{cpu_pct:5.1f}%', cpu_clr)}  "
                f"{color(f'{format_kb(rss_kb):>10}', theme['ram'])}"
            )
    else:
        lines.append("  (no processes readable)")

    # ── VOLTAGES ──
    lines.append("-" * 110)
    lines.append(color(" VOLTAGES ", theme["label"]))
    if voltages:
        for key, val in voltages.items():
            lines.append(f"{key[-60:]:<60} {val:>7.3f} V")
    else:
        lines.append("N/A (install/configure lm-sensors)")

    # ── LISTENING PORTS (security panel) ──
    lines.append("-" * 110)
    lines.append(color(" LISTENING PORTS ", theme["label"]))
    if listeners:
        lines.append(color(f"  {'PROTO':<6}{'PORT':>8}  {'PROCESS':<24}{'PID':>8}", theme["dim"]))
        sensitive = {"22", "23", "3389", "5900", "445", "139", "21"}
        for lp in listeners:
            proto = lp["proto"]
            port = lp["port"]
            proc = (lp["proc"] or "?")[:24]
            pid_str = lp["pid"] or "-"
            port_clr = theme["bad"] if port in sensitive else theme["good"]
            port_cell = color(f"{port:>8}", port_clr)
            lines.append(f"  {proto:<6}{port_cell}  {proc:<24}{pid_str:>8}")
    else:
        lines.append(color("  (install iproute2 for `ss` command to enable)", theme["dim"]))

    lines.append("=" * 110)
    lines.append(color(f" Ctrl+C to quit  [theme: {[k for k,v in THEMES.items() if v is theme][0]}] ", theme["dim"]))
    return "\n".join(lines)


def _check_environment() -> None:
    """Print hints for optional tools on first run."""
    hints = []
    if not shutil.which("nvidia-smi"):
        hints.append("  - nvidia-smi not found (GPU stats unavailable)")
    if not shutil.which("sensors"):
        hints.append("  - lm-sensors not found (install: sudo apt install lm-sensors)")
    if not os.path.exists("/proc/stat"):
        hints.append("  - /proc/stat not found — this script requires Linux")

    if hints:
        print("\n  \033[36mEnvironment check:\033[0m")
        for h in hints:
            print(f"  \033[33m{h}\033[0m")
        print("  \033[90mThese are optional — monitor will work without them.\033[0m\n")
        time.sleep(1.5)


def main() -> None:
    parser = argparse.ArgumentParser(description="Real-time terminal system monitor with graphs.")
    parser.add_argument("--interval", type=float, default=1.0, help="Refresh interval in seconds")
    parser.add_argument("--mount", type=str, default="/", help="Disk mount point to monitor")
    parser.add_argument(
        "--theme",
        type=str,
        default="classic",
        choices=sorted(THEMES.keys()),
        help="Color theme",
    )
    args = parser.parse_args()

    _check_environment()

    theme = THEMES[args.theme]
    monitor = Monitor()
    interval = max(0.2, args.interval)

    try:
        while True:
            frame = render_dashboard(monitor, args.mount, theme)
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.write(frame)
            sys.stdout.flush()
            time.sleep(interval)
    except KeyboardInterrupt:
        sys.stdout.write("\n")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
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


class Monitor:
    def __init__(self) -> None:
        self.history = History(size=80)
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
        td = total - self.last_cpu_total
        idd = idle - self.last_cpu_idle
        self.last_cpu_total = total
        self.last_cpu_idle = idle
        if td <= 0:
            return 0.0
        return max(td - idd, 0) * 100.0 / td

    def _read_per_cpu_times(self) -> List[Tuple[int, int]]:
        result: List[Tuple[int, int]] = []
        with open("/proc/stat", "r", encoding="utf-8") as f:
            for line in f:
                if not line.startswith("cpu"):
                    break
                parts = line.split()
                tag = parts[0]
                if not (tag.startswith("cpu") and len(tag) > 3 and tag[3:].isdigit()):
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
                out.append(max(td - id_, 0) * 100.0 / td)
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
        rs = ws = 0
        for line in lines:
            parts = line.split()
            if len(parts) < 14:
                continue
            dev = parts[2]
            if dev.startswith(("loop", "ram", "sr")):
                continue
            rs += int(parts[5])
            ws += int(parts[9])
        rb, wb = rs * 512, ws * 512
        cur = (rb, wb)
        if self.last_disk_bytes is None or self.last_disk_time is None:
            self.last_disk_bytes = cur
            self.last_disk_time = now
            return 0.0, 0.0
        elapsed = max(now - self.last_disk_time, 1e-6)
        rr = (cur[0] - self.last_disk_bytes[0]) / elapsed / (1024**2)
        wr = (cur[1] - self.last_disk_bytes[1]) / elapsed / (1024**2)
        self.last_disk_bytes = cur
        self.last_disk_time = now
        return max(rr, 0.0), max(wr, 0.0)

    def get_cpu_temperature(self) -> Optional[float]:
        for base in ("/sys/class/thermal", "/sys/class/hwmon"):
            if not os.path.isdir(base):
                continue
            try:
                names = os.listdir(base)
            except OSError:
                continue
            for name in names:
                if base.endswith("thermal") and not name.startswith("thermal_zone"):
                    continue
                temp_path = os.path.join(base, name, "temp")
                type_path = os.path.join(base, name, "type")
                if not os.path.exists(temp_path):
                    # hwmon uses temp*_input
                    try:
                        for f in os.listdir(os.path.join(base, name)):
                            if re.match(r"temp\d+_input$", f):
                                temp_path = os.path.join(base, name, f)
                                break
                    except OSError:
                        continue
                try:
                    with open(temp_path, "r", encoding="utf-8") as f:
                        raw = f.read().strip()
                    val = float(raw)
                    c = val / 1000.0 if val > 1000 else val
                    zone_type = ""
                    if os.path.exists(type_path):
                        with open(type_path, "r", encoding="utf-8") as f:
                            zone_type = f.read().strip().lower()
                    if (any(x in zone_type for x in ["cpu", "pkg", "x86", "soc", "tctl"])
                            or "thermal" not in base):
                        return c
                except Exception:
                    continue
        return None

    def get_gpu_snapshot(self) -> Optional[GpuSnapshot]:
        if shutil.which("nvidia-smi") is None:
            return None
        try:
            r = subprocess.run(
                ["nvidia-smi",
                 "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2, check=False,
            )
        except Exception:
            return None
        if r.returncode != 0 or not r.stdout.strip():
            return None
        parts = [p.strip() for p in r.stdout.strip().splitlines()[0].split(",")]
        if len(parts) < 6:
            return None
        def _f(s: str) -> Optional[float]:
            try:
                return float(s)
            except ValueError:
                return None
        return GpuSnapshot(parts[0], _f(parts[1]), _f(parts[2]), _f(parts[3]), _f(parts[4]), _f(parts[5]))

    def _read_net_bytes(self) -> Tuple[int, int]:
        rx = tx = 0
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
            rx += int(parts[0])
            tx += int(parts[8])
        return rx, tx

    def get_network_rates(self) -> Tuple[float, float, int, int]:
        now = time.time()
        rx, tx = self._read_net_bytes()
        if self.last_net_bytes is None or self.last_net_time is None:
            self.last_net_bytes = (rx, tx)
            self.last_net_time = now
            return 0.0, 0.0, rx, tx
        elapsed = max(now - self.last_net_time, 1e-6)
        d = max((rx - self.last_net_bytes[0]) / elapsed, 0.0)
        u = max((tx - self.last_net_bytes[1]) / elapsed, 0.0)
        self.last_net_bytes = (rx, tx)
        self.last_net_time = now
        return d, u, rx, tx

    def get_tcp_established_count(self) -> int:
        c = 0
        for path in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for line in f.readlines()[1:]:
                        parts = line.split()
                        if len(parts) >= 4 and parts[3] == "01":
                            c += 1
            except OSError:
                continue
        return c

    def get_top_processes(self, n: int = 5) -> List[Dict[str, object]]:
        now = time.time()
        clk = float(os.sysconf("SC_CLK_TCK") or 100)
        page_kib = float(os.sysconf("SC_PAGE_SIZE") or 4096) / 1024.0
        rows: List[Dict[str, object]] = []
        try:
            entries = os.listdir("/proc")
        except OSError:
            return rows
        seen = set()
        for entry in entries:
            if not entry.isdigit():
                continue
            pid = int(entry)
            seen.add(pid)
            try:
                with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as f:
                    stat = f.read()
                lp = stat.find("(")
                rp = stat.rfind(")")
                if lp < 0 or rp < 0:
                    continue
                comm = stat[lp + 1:rp]
                fields = stat[rp + 2:].split()
                if len(fields) < 22:
                    continue
                cpu_s = (float(fields[11]) + float(fields[12])) / clk
                rss_kb = float(fields[21]) * page_kib
            except (OSError, ValueError, IndexError):
                continue
            cpu_pct = 0.0
            prev = self.last_proc_cpu.get(pid)
            if prev is not None:
                lt, lc = prev
                el = now - lt
                if el > 0:
                    cpu_pct = max((cpu_s - lc) / el * 100.0, 0.0)
            self.last_proc_cpu[pid] = (now, cpu_s)
            rows.append({"pid": pid, "name": comm, "cpu": cpu_pct, "rss_kb": rss_kb})
        self.last_proc_cpu = {k: v for k, v in self.last_proc_cpu.items() if k in seen}
        rows.sort(key=lambda r: float(r["cpu"]), reverse=True)
        return rows[:n]

    def get_listening_ports(self, n: int = 6) -> List[Dict[str, str]]:
        ss = shutil.which("ss")
        if ss is None:
            return []
        try:
            r = subprocess.run([ss, "-tunlpH"],
                               capture_output=True, text=True, timeout=1, check=False)
        except Exception:
            return []
        if r.returncode != 0:
            return []
        rows: List[Dict[str, str]] = []
        seen: set = set()
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            proto = parts[0]
            port = parts[4].rsplit(":", 1)[-1]
            proc_field = " ".join(parts[6:]) if len(parts) > 6 else ""
            m = re.search(r'\(\("([^"]+)"', proc_field)
            proc = m.group(1) if m else "?"
            key = (proto, port)
            if key in seen:
                continue
            seen.add(key)
            rows.append({"proto": proto, "port": port, "proc": proc})
        return rows[:n]

    def get_battery_info(self) -> Optional[Dict[str, object]]:
        base = "/sys/class/power_supply"
        if not os.path.isdir(base):
            return None
        for name in sorted(os.listdir(base)):
            if not name.startswith("BAT"):
                continue
            d = os.path.join(base, name)
            try:
                with open(os.path.join(d, "capacity")) as f:
                    pct = int(f.read().strip())
                status = "Unknown"
                if os.path.exists(os.path.join(d, "status")):
                    with open(os.path.join(d, "status")) as f:
                        status = f.read().strip()
                return {"percent": pct, "status": status}
            except OSError:
                continue
        return None

    def get_uptime(self) -> str:
        try:
            with open("/proc/uptime") as f:
                secs = float(f.read().split()[0])
        except (OSError, ValueError):
            return "?"
        d, secs = divmod(int(secs), 86400)
        h, secs = divmod(secs, 3600)
        m, _ = divmod(secs, 60)
        if d:
            return f"{d}d {h}h"
        if h:
            return f"{h}h {m}m"
        return f"{m}m"


def color(text: str, code: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m"


def visible_len(s: str) -> int:
    return len(re.sub(r"\x1b\[[0-9;]*m", "", s))


def progress_bar(pct: float, width: int, fill_color: str, empty_color: str) -> str:
    pct = max(0.0, min(pct, 100.0))
    filled = int(round(pct / 100.0 * width))
    return color("█" * filled, fill_color) + color("░" * (width - filled), empty_color)


def sparkline(values: List[float], width: int, max_val: float) -> str:
    bars = " ▁▂▃▄▅▆▇█"
    if not values:
        return " " * width
    pts = list(values)
    if len(pts) > width:
        pts = pts[-width:]
    else:
        pts = [pts[0]] * (width - len(pts)) + pts
    out = []
    for v in pts:
        norm = 0.0 if max_val <= 0 else max(0.0, min(v / max_val, 1.0))
        out.append(bars[int(norm * (len(bars) - 1))])
    return "".join(out)


def status_dot(value: Optional[float], warn: float, crit: float, theme: Dict[str, str]) -> str:
    if value is None:
        return color("●", theme["dim"])
    if value >= crit:
        return color("●", theme["bad"])
    if value >= warn:
        return color("●", theme["warn"])
    return color("●", theme["good"])


def fmt_bps(b: float) -> str:
    units = ("B", "K", "M", "G")
    i, v = 0, b
    while v >= 1024 and i < len(units) - 1:
        v /= 1024
        i += 1
    return f"{v:5.1f}{units[i]}/s"


def fmt_bytes(b: float) -> str:
    units = ("B", "K", "M", "G", "T")
    i, v = 0, b
    while v >= 1024 and i < len(units) - 1:
        v /= 1024
        i += 1
    return f"{v:.1f}{units[i]}"


def fmt_kb(kb: float) -> str:
    if kb < 1024:
        return f"{kb:.0f}K"
    if kb < 1024 * 1024:
        return f"{kb/1024:.0f}M"
    return f"{kb/1024/1024:.1f}G"


def truncate(s: str, w: int) -> str:
    """Truncate a possibly-ANSI-colored string to visible width w."""
    if visible_len(s) <= w:
        return s
    # Strip color and just truncate plain text — simpler than ANSI-aware truncation
    plain = re.sub(r"\x1b\[[0-9;]*m", "", s)
    return plain[:w]


def render(monitor: Monitor, theme: Dict[str, str], theme_name: str,
           term_w: int, mount: str) -> str:
    cpu = monitor.get_cpu_usage()
    per_cpu = monitor.get_per_cpu_usage()
    ram_pct, ram_used, ram_total = monitor.get_ram_usage()
    disk_pct, disk_used, disk_total = monitor.get_disk_usage(mount)
    rd, wr = monitor.get_disk_throughput_mb_s()
    cpu_temp = monitor.get_cpu_temperature()
    gpu = monitor.get_gpu_snapshot()
    bat = monitor.get_battery_info()
    dn_bps, up_bps, rx_total, tx_total = monitor.get_network_rates()
    tcp_est = monitor.get_tcp_established_count()
    procs = monitor.get_top_processes(n=5)
    ports = monitor.get_listening_ports(n=6)
    uptime = monitor.get_uptime()

    monitor.history.cpu.append(cpu)
    monitor.history.ram.append(ram_pct)

    width = max(80, min(term_w, 140))
    bar_w = max(10, min(20, width // 6))
    spark_w = max(10, min(30, width - 50))

    L: List[str] = []

    # 1: header
    title = color(" MONITOR ", theme["header"])
    ts = color(datetime.now().strftime("%H:%M:%S"), theme["label"])
    up_lbl = color(f"up {uptime}", theme["dim"])
    th = color(f"[{theme_name}]", theme["dim"])
    L.append(f"{title} {ts}  {up_lbl}  {th}")

    # 2: status lights
    dots = (
        f"{status_dot(cpu, 60, 85, theme)} CPU "
        f"{status_dot(ram_pct, 70, 90, theme)} RAM "
        f"{status_dot(disk_pct, 80, 95, theme)} DSK "
        f"{status_dot(cpu_temp, 70, 85, theme)} TMP "
        f"{status_dot(gpu.utilization_percent if gpu else None, 60, 85, theme)} GPU "
        f"{status_dot((dn_bps + up_bps) / (1024 * 1024), 50, 200, theme)} NET "
        f"{status_dot(float(tcp_est), 200, 1000, theme)} CONN"
    )
    L.append(" " + dots)

    # 3: separator
    L.append(color("─" * width, theme["dim"]))

    # 4: CPU
    cpu_spark = sparkline(list(monitor.history.cpu), spark_w, 100.0)
    L.append(f"CPU  {color(f'{cpu:5.1f}%', theme['cpu'])} "
             f"[{progress_bar(cpu, bar_w, theme['cpu'], theme['dim'])}] "
             f"{color(cpu_spark, theme['cpu'])}")

    # 5: per-thread CPU (one line; truncate if needed)
    if per_cpu:
        chunks: List[str] = []
        for i, p in enumerate(per_cpu):
            c = theme["bad"] if p >= 80 else (theme["warn"] if p >= 50 else theme["good"])
            chunks.append(f"T{i}:{color(f'{int(p):2d}%', c)}")
        line = "     " + " ".join(chunks)
        L.append(truncate(line, width))

    # 6: RAM
    ram_spark = sparkline(list(monitor.history.ram), spark_w, 100.0)
    L.append(f"RAM  {color(f'{ram_pct:5.1f}%', theme['ram'])} "
             f"[{progress_bar(ram_pct, bar_w, theme['ram'], theme['dim'])}] "
             f"{color(f'{ram_used:.1f}/{ram_total:.1f}G', theme['dim'])}  "
             f"{color(ram_spark, theme['ram'])}")

    # 7: DISK
    L.append(f"DISK {color(f'{disk_pct:5.1f}%', theme['disk'])} "
             f"[{progress_bar(disk_pct, bar_w, theme['disk'], theme['dim'])}] "
             f"{color(f'{disk_used:.0f}/{disk_total:.0f}G', theme['dim'])}  "
             f"R/W: {color(f'{rd:5.1f}', theme['io'])}/{color(f'{wr:5.1f}', theme['io'])} {color('MiB/s', theme['dim'])}")

    # 8: TEMP / BATTERY (combined)
    temp_str = color(f"{cpu_temp:.0f}°C", theme["temp"]) if cpu_temp is not None else color("N/A", theme["dim"])
    if bat is not None:
        bp = int(bat["percent"])
        bc = theme["bad"] if bp < 20 else (theme["warn"] if bp < 50 else theme["battery"])
        bat_str = f"BAT {color(f'{bp}%', bc)} {color(str(bat['status']), theme['dim'])}"
    else:
        bat_str = ""
    gpu_str = ""
    if gpu and gpu.utilization_percent is not None:
        gpu_str = f"GPU {color(f'{gpu.utilization_percent:.0f}%', theme['gpu'])} {color(gpu.name[:18], theme['dim'])}"
    elif gpu:
        gpu_str = f"GPU {color(gpu.name[:18], theme['dim'])}"
    L.append(f"TEMP {temp_str}   {gpu_str}   {bat_str}".strip())

    # 9: NETWORK
    L.append(
        f"NET  {color('▼', theme['net_down'])} {color(fmt_bps(dn_bps), theme['net_down'])}   "
        f"{color('▲', theme['net_up'])} {color(fmt_bps(up_bps), theme['net_up'])}   "
        f"{color('TCP', theme['label'])} {color(str(tcp_est), theme['gpu'])}   "
        f"{color('Σ', theme['dim'])} {color(fmt_bytes(rx_total), theme['dim'])}↓ "
        f"{color(fmt_bytes(tx_total), theme['dim'])}↑"
    )

    # 10: separator
    L.append(color("─" * width, theme["dim"]))

    # 11: PROCESSES header
    L.append(color(f"  {'PID':>6}  {'CPU%':>5}  {'RSS':>5}  NAME", theme["label"]))

    # 12-16: top 5 processes
    for p in procs:
        cpu_pct = float(p["cpu"])
        cclr = theme["bad"] if cpu_pct >= 80 else (theme["warn"] if cpu_pct >= 50 else theme["good"])
        L.append(
            f"  {color(str(p['pid']), theme['dim']):>6}"
            f"  {color(f'{cpu_pct:4.1f}%', cclr)}"
            f"  {color(fmt_kb(float(p['rss_kb'])), theme['ram']):>5}"
            f"  {str(p['name'])[:30]}"
        )
    # pad to always-5 process rows so the layout is stable even when fewer processes
    for _ in range(5 - len(procs)):
        L.append("")

    # 17: PORTS (one line)
    if ports:
        sensitive = {"22", "23", "21", "445", "139", "3389", "5900"}
        bits = []
        for p in ports:
            pc = theme["bad"] if p["port"] in sensitive else theme["good"]
            bits.append(f"{p['proto']}:{color(p['port'], pc)}({p['proc'][:8]})")
        ports_line = "PORTS " + "  ".join(bits)
    else:
        ports_line = color("PORTS (install iproute2 for `ss` command)", theme["dim"])
    L.append(truncate(ports_line, width))

    # 18: footer
    L.append(color("─" * width, theme["dim"]))
    L.append(color(f" Ctrl+C to quit  •  theme={theme_name}  •  --theme to change", theme["dim"]))

    return "\n".join(L)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compact real-time terminal system monitor.")
    parser.add_argument("--interval", type=float, default=1.0, help="Refresh seconds (default 1.0)")
    parser.add_argument("--mount", type=str, default="/", help="Disk mount to monitor")
    parser.add_argument("--theme", choices=sorted(THEMES.keys()), default="classic",
                        help="Color theme")
    parser.add_argument("--no-alt-buffer", action="store_true",
                        help="Don't switch to alt screen buffer (debug)")
    args = parser.parse_args()

    theme = THEMES[args.theme]
    monitor = Monitor()
    interval = max(0.2, args.interval)

    use_alt = not args.no_alt_buffer

    def _restore() -> None:
        if use_alt:
            sys.stdout.write("\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()

    # Handle SIGTERM (and SIGHUP where available) too — not just Ctrl+C —
    # so the terminal isn't left in alt-buffer mode if the user kills the proc.
    def _sig_exit(signum, frame):  # noqa: ARG001
        _restore()
        sys.exit(0)
    signal.signal(signal.SIGTERM, _sig_exit)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _sig_exit)

    # Entry: switch to alt screen buffer + hide cursor + clear
    if use_alt:
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")
        sys.stdout.flush()

    try:
        while True:
            try:
                term_w = shutil.get_terminal_size((100, 24)).columns
            except Exception:
                term_w = 100
            frame = render(monitor, theme, args.theme, term_w, args.mount)
            # Per-line clear-to-EOL prevents residual chars from previous frame
            frame = frame.replace("\n", "\x1b[K\n")
            # Atomic write: home, frame, clear-to-end-of-screen
            sys.stdout.write(f"\x1b[H{frame}\x1b[J")
            sys.stdout.flush()
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        _restore()


if __name__ == "__main__":
    main()

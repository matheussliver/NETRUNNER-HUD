#!/usr/bin/env python3
"""Moto Z2 HUD: serves laptop stats (JSON) and a dashboard page on localhost.

The phone reaches it through an SSH reverse tunnel, so it never listens on the LAN.
"""
import json
import os
import re
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

import hud_screen
import hud_theme
from claude_attention import dismiss_items
from hud_integrations import Integrations
from hud_quick import quick_action
from hud_system import MEDIA_ACTIONS, audio_outputs, media_control, set_audio_output, volume_control
from hud_launcher import Launcher
from hud_privacy import apply as privacy_apply, status as privacy_status
from hud_kill import KillRefused, describe_processes, kill_process

HOST = "127.0.0.1"
PORT = int(os.environ.get("HUD_PORT", "9100"))
SAMPLE_INTERVAL_S = 1.0
TOP_PROCESS_COUNT = 8
STATIC_DIR = Path(__file__).resolve().parent
DISK_MOUNT = "/"

_latest = {}
_proc_table = []  # (pid, cpu%, rss) for every process, sorted by cpu
PROC_VIEW_LIMIT = 40
SKETCH_DIR = Path.home() / "Notas"
MAX_SKETCH_BYTES = 12 * 2**20
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
SKETCH_NAME = re.compile(r"rascunho-(\d{8}-\d{6})(?:-(\d{1,2}))?\.png")
GALLERY_LIMIT = 30
REQUEST_TIMEOUT_S = 30  # a stuck client or frozen tunnel must not hold a thread forever
LOCAL_NAMES = ("localhost", "127.0.0.1")
SECURITY_HEADERS = (("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
                    ("Referrer-Policy", "no-referrer"))
FONTS = {name: STATIC_DIR / "fonts" / name for name in (
    "orbitron.woff2", "share-tech-mono.woff2", "press-start-2p.woff2", "vt323.woff2", "pixelify-sans.woff2")}
FONT_CACHE_S = 30 * 86400
ICON_CACHE_S = 3600  # an icon theme change shows up within the hour
SKETCH_CACHE_S = 86400  # sketches are never overwritten, so the tablet may keep them
_lock = threading.Lock()
_integrations = Integrations()
_launcher = Launcher()


def _read_int(path):
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def _gpu_busy_percent():
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]")):
        value = _read_int(card / "device" / "gpu_busy_percent")
        if value is not None:
            return value
    return None


def _temperatures():
    temps = psutil.sensors_temperatures()

    def pick(chip, preferred):
        entries = temps.get(chip, [])
        for entry in entries:
            if entry.label in preferred:
                return round(entry.current, 1)
        return round(entries[0].current, 1) if entries else None

    return {
        "cpu": pick("k10temp", ("Tctl", "Tdie")),
        "gpu": pick("amdgpu", ("edge",)),
        "ssd": pick("nvme", ("Composite",)),
    }


def _fan_rpm():
    for entries in psutil.sensors_fans().values():
        if entries:
            return entries[0].current
    return None


def _battery():
    battery = psutil.sensors_battery()
    if battery is None:
        return None
    plugged = battery.power_plugged
    if plugged is None:
        status = Path("/sys/class/power_supply/BAT0/status")
        plugged = status.exists() and status.read_text().strip() != "Discharging"
    return {"percent": round(battery.percent, 1), "plugged": bool(plugged)}


class ProcessTracker:
    """Keeps psutil.Process objects alive between samples so cpu_percent is meaningful."""

    def __init__(self):
        self._procs = {}

    def top(self, count):
        alive = {}
        usage = []
        for proc in psutil.process_iter(["name", "memory_info", "uids"]):
            known = self._procs.get(proc.pid)
            try:
                if known is None:
                    proc.cpu_percent(None)
                    alive[proc.pid] = proc
                    continue
                alive[proc.pid] = known
                uids = proc.info["uids"]
                usage.append((known.cpu_percent(None), proc.info["name"] or "?", proc.info["memory_info"],
                              proc.pid, bool(uids and uids.real == os.getuid())))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        self._procs = alive
        usage.sort(key=lambda item: item[0], reverse=True)
        cores = psutil.cpu_count() or 1
        global _proc_table
        table = [(pid, round(cpu / cores, 1), mem.rss if mem else 0) for cpu, _n, mem, pid, _m in usage]
        with _lock:
            _proc_table = table
        return [
            {"name": name[:22], "cpu": round(cpu / cores, 1), "mem_mb": round(mem.rss / 2**20) if mem else 0,
             "pid": pid, "mine": mine}
            for cpu, name, mem, pid, mine in usage[:count]
        ]


def _snapshot(tracker, prev_disk, prev_net, elapsed):
    """One sample of the laptop's state; rates are computed against the previous counters."""
    disk = psutil.disk_io_counters()
    net = psutil.net_io_counters()
    per_core = psutil.cpu_percent(percpu=True)
    mem = psutil.virtual_memory()
    swap = psutil.swap_memory()
    usage = psutil.disk_usage(DISK_MOUNT)
    freq = psutil.cpu_freq()
    snapshot = {
        "host": socket.gethostname(),
        "time": time.time(),
        "uptime_s": int(time.time() - psutil.boot_time()),
        "load": [round(x, 2) for x in os.getloadavg()],
        "cpu": {
            "total": round(sum(per_core) / len(per_core), 1),
            "cores": per_core,
            "freq_mhz": round(freq.current) if freq else None,
        },
        "gpu_busy": _gpu_busy_percent(),
        "mem": {"used": mem.used, "total": mem.total, "percent": mem.percent},
        "swap": {"used": swap.used, "total": swap.total, "percent": swap.percent},
        "disk": {
            "used": usage.used,
            "total": usage.total,
            "percent": usage.percent,
            "read_bps": (disk.read_bytes - prev_disk.read_bytes) / elapsed,
            "write_bps": (disk.write_bytes - prev_disk.write_bytes) / elapsed,
        },
        "net": {
            "rx_bps": (net.bytes_recv - prev_net.bytes_recv) / elapsed,
            "tx_bps": (net.bytes_sent - prev_net.bytes_sent) / elapsed,
        },
        "temps": _temperatures(),
        "fan_rpm": _fan_rpm(),
        "battery": _battery(),
        "procs": tracker.top(TOP_PROCESS_COUNT),
    }
    return snapshot, disk, net


def _sampler():
    psutil.cpu_percent(percpu=True)
    tracker = ProcessTracker()
    tracker.top(0)
    prev_disk = psutil.disk_io_counters()
    prev_net = psutil.net_io_counters()
    prev_time = time.monotonic()
    while True:
        time.sleep(SAMPLE_INTERVAL_S)
        try:
            now = time.monotonic()
            snapshot, prev_disk, prev_net = _snapshot(tracker, prev_disk, prev_net, max(now - prev_time, 1e-6))
            prev_time = now
            with _lock:
                _latest.clear()
                _latest.update(snapshot)
        except Exception as exc:  # keep sampling even if one sensor read fails
            print(f"sample failed: {exc!r}", flush=True)


def _write_new_sketch(data):
    """Write a PNG to SKETCH_DIR without ever overwriting an earlier one."""
    SKETCH_DIR.mkdir(parents=True, exist_ok=True)
    stem = time.strftime("rascunho-%Y%m%d-%H%M%S")
    for n in range(1, 100):
        target = SKETCH_DIR / (f"{stem}.png" if n == 1 else f"{stem}-{n}.png")
        try:
            with target.open("xb") as fh:
                fh.write(data)
            return target
        except FileExistsError:
            continue
    raise FileExistsError(f"too many sketches named {stem}")


def _sketch_key(name):
    """Sort key: timestamp, then the -N suffix of saves made in the same second."""
    match = SKETCH_NAME.fullmatch(name)
    return (match.group(1), int(match.group(2) or 1))


def _list_sketches():
    try:
        entries = [p for p in SKETCH_DIR.iterdir() if SKETCH_NAME.fullmatch(p.name) and p.is_file()]
    except OSError:
        return []
    entries.sort(key=lambda p: _sketch_key(p.name), reverse=True)
    out = []
    for path in entries[:GALLERY_LIMIT]:
        stat = path.stat()
        out.append({"name": path.name, "bytes": stat.st_size, "mtime": stat.st_mtime})
    return out


def _sketch_path(name):
    """The file for a gallery name, or None if the name is not a sketch name."""
    if not SKETCH_NAME.fullmatch(name):
        return None
    path = SKETCH_DIR / name
    return path if path.parent == SKETCH_DIR else None


def _display_path(path):
    try:
        return f"~/{path.relative_to(Path.home())}"
    except ValueError:
        return str(path)


class Handler(BaseHTTPRequestHandler):
    timeout = REQUEST_TIMEOUT_S

    def end_headers(self):
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        super().end_headers()

    def _trusted(self):
        """Refuse requests whose Host or Origin is not this server on localhost.

        A web page can point its own domain at 127.0.0.1 (DNS rebinding) and then call
        the API as same-origin, custom header included; its Host header still names
        that domain, so checking it closes the hole. Answers 403 when refusing.
        """
        port = self.server.server_address[1]
        allowed = {f"{name}:{port}" for name in LOCAL_NAMES}
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        if host in allowed and (origin is None or origin.lower() in {f"http://{a}" for a in allowed}):
            return True
        self._send(403, b"forbidden", "text/plain")
        return False

    def _send(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._trusted():
            return
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path == "/api/procs":
            sort_by_mem = "sort=mem" in self.path
            with _lock:
                table = list(_proc_table)
            if sort_by_mem:
                table.sort(key=lambda row: row[2], reverse=True)
            body = json.dumps({"procs": describe_processes(table[:PROC_VIEW_LIMIT]),
                               "total": len(table)}).encode()
            self._send(200, body, "application/json")
        elif path == "/api/sketches":
            self._send(200, json.dumps({"ok": True, "sketches": _list_sketches()}).encode(), "application/json")
        elif path.startswith("/api/sketch/"):
            self._send_sketch(path.removeprefix("/api/sketch/"))
        elif path == "/api/audio/outputs":
            try:
                body = json.dumps({"ok": True, "outputs": audio_outputs()}).encode()
            except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
                self._send(409, json.dumps({"ok": False, "error": str(exc)[:120]}).encode(), "application/json")
                return
            self._send(200, body, "application/json")
        elif path == "/api/privacy":
            self._send(200, json.dumps({"ok": True, **privacy_status()}).encode(), "application/json")
        elif path == "/api/launcher":
            self._send(200, json.dumps({"ok": True, **_launcher.catalog()}).encode(), "application/json")
        elif path.startswith("/api/launcher/icon/"):
            self._send_icon(path.removeprefix("/api/launcher/icon/"))
        elif path == "/api/theme":
            body = {"ok": True, "theme": hud_theme.current(hud_theme.CONFIG_PATH), "themes": list(hud_theme.THEMES)}
            self._send(200, json.dumps(body).encode(), "application/json")
        elif path == "/api/stats":
            with _lock:
                payload = {**_latest, **_integrations.snapshot()}
            payload["theme"] = hud_theme.current(hud_theme.CONFIG_PATH)
            body = json.dumps(payload).encode()
            self._send(200, body, "application/json")
        elif path.startswith("/fonts/") and path.removeprefix("/fonts/") in FONTS:
            self._send_font(FONTS[path.removeprefix("/fonts/")])
        elif path in ("/", "/index.html"):
            self._send(200, (STATIC_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        else:
            self._send(404, b"not found", "text/plain")

    def _send_icon(self, app_id):
        try:
            data, ctype = _launcher.icon(app_id)
        except (ValueError, LookupError, OSError):
            self._send(404, b"not found", "text/plain")
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", f"public, max-age={ICON_CACHE_S}")
        # icons may be SVG: if one is opened directly, nothing inside it may run or load
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_font(self, target):
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "font/woff2")
        self.send_header("Cache-Control", f"public, max-age={FONT_CACHE_S}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_sketch(self, name):
        target = _sketch_path(name)
        if target is None:
            self._send(400, b"bad sketch name", "text/plain")
            return
        try:
            data = target.read_bytes()
        except (FileNotFoundError, IsADirectoryError):
            self._send(404, b"not found", "text/plain")
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Cache-Control", f"private, max-age={SKETCH_CACHE_S}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        length = max(0, min(int(self.headers.get("Content-Length") or 0), 4096))  # -1 would read to EOF
        return json.loads(self.rfile.read(length) or b"{}")

    def _kill(self):
        try:
            body = self._read_json()
            result = kill_process(int(body["pid"]), str(body["name"]), str(body.get("signal", "TERM")))
        except KillRefused as exc:
            self._send(409, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
            return
        except (ValueError, KeyError, TypeError):
            self._send(400, b'{"ok": false, "error": "bad request"}', "application/json")
            return
        self._send(200, json.dumps({"ok": True, **result}).encode(), "application/json")

    def _guarded(self, action):
        """Run action() and answer 200 with its dict, 400 on bad input, 409 if the command failed."""
        try:
            result = action()
        except ValueError as exc:
            self._send(400, json.dumps({"ok": False, "error": str(exc)[:120]}).encode(), "application/json")
            return
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
            self._send(409, json.dumps({"ok": False, "error": str(exc)[:120]}).encode(), "application/json")
            return
        self._send(200, json.dumps({"ok": True, **(result or {})}).encode(), "application/json")

    def _dismiss_attention(self):
        body = self._read_json()
        dismiss_items(body.get("items") if isinstance(body, dict) else None)
        return {}

    def _launch(self):
        body = self._read_json()
        if not isinstance(body, dict):
            raise ValueError("bad request")
        return _launcher.launch(body.get("kind"), body.get("id"))

    def _set_output(self):
        body = self._read_json()
        name = body.get("name") if isinstance(body, dict) else None
        return {"outputs": set_audio_output(name)}

    def _volume(self):
        try:
            body = self._read_json()
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
            state = volume_control(body.get("action"), body.get("percent"))
        except ValueError as exc:
            self._send(400, json.dumps({"ok": False, "error": str(exc)[:120]}).encode(), "application/json")
            return
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
            self._send(409, json.dumps({"ok": False, "error": str(exc)[:120]}).encode(), "application/json")
            return
        self._send(200, json.dumps({"ok": True, "volume": state}).encode(), "application/json")

    def _save_sketch(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send(400, b'{"ok": false, "error": "Content-Length invalido"}', "application/json")
            return
        if not 0 < length <= MAX_SKETCH_BYTES:
            self._send(413, b'{"ok": false, "error": "tamanho invalido"}', "application/json")
            return
        data = self.rfile.read(length)
        if not data.startswith(PNG_MAGIC):
            self._send(400, b'{"ok": false, "error": "nao e PNG"}', "application/json")
            return
        try:
            target = _write_new_sketch(data)
        except OSError as exc:  # disk full, ~/Notas not writable, 99 saves in one second
            print(f"sketch save failed: {exc}", flush=True)
            self._send(507, b'{"ok": false, "error": "nao foi possivel gravar em ~/Notas"}', "application/json")
            return
        body = json.dumps({"ok": True, "path": _display_path(target), "bytes": len(data)})
        self._send(200, body.encode(), "application/json")

    def do_POST(self):
        if not self._trusted():
            return
        path = self.path.split("?", 1)[0]
        if path == "/api/sketch":
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            self._save_sketch()
            return
        if path == "/api/attention/dismiss":
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            self._guarded(self._dismiss_attention)
            return
        if path == "/api/privacy":
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            self._guarded(lambda: privacy_apply(self._read_json()))
            return
        if path == "/api/theme":
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            self._guarded(lambda: hud_theme.choose(self._read_json(), hud_theme.CONFIG_PATH))
            return
        if path == "/api/launch":
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            self._guarded(self._launch)
            return
        if path == "/api/audio/output" or path.startswith("/api/quick/"):
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            if path == "/api/audio/output":
                self._guarded(self._set_output)
            else:
                self._guarded(lambda: quick_action(path.removeprefix("/api/quick/")))
            return
        if path == "/api/volume":
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            self._volume()
            return
        if path == "/api/proc/kill":
            if self.headers.get("X-HUD") != "1":
                self._send(403, b"forbidden", "text/plain")
                return
            self._kill()
            return
        action = path.removeprefix("/api/media/")
        # the custom header forces a CORS preflight, so other sites cannot trigger this
        if self.headers.get("X-HUD") != "1" or action == path or action not in MEDIA_ACTIONS:
            self._send(403, b"forbidden", "text/plain")
            return
        try:
            media_control(action)
        except Exception as exc:  # player vanished, D-Bus hiccup, etc.
            self._send(409, json.dumps({"ok": False, "error": str(exc)[:120]}).encode(), "application/json")
            return
        self._send(200, b'{"ok": true}', "application/json")

    def log_message(self, *_args):
        pass


def main():
    threading.Thread(target=_sampler, daemon=True).start()
    _integrations.start()
    if os.environ.get("HUD_TABLET_SCREEN", "1") != "0":
        try:
            hud_screen.start()
        except Exception as exc:  # no D-Bus session: the HUD still runs, the tablet just stays on
            print(f"tablet screen sync disabled: {exc!r}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()

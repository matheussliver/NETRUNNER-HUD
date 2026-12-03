"""NODES feed: battery and uptime of the phone and the tablet, read over SSH.

The tablet's battery is worn: under load its voltage sags and it resets around
3.5 V, so the voltage is what the HUD highlights. Units differ between kernels,
so readings are normalised (microvolts -> V, microamps or milliamps -> mA).
"""
import subprocess

# (label, ssh host, needs root): Android 15 hides battery sysfs and /proc/uptime from apps
NODES = (("MOTO-Z2", "motoz2", True), ("TAB-A", "tabletp550", False))
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "ControlMaster=auto", "-o", "ControlPath=~/.ssh/cm-hud-%r@%h:%p", "-o", "ControlPersist=120"]
SSH_TIMEOUT_S = 12
READ_CMD = (
    "B=/sys/class/power_supply/battery; "
    "for f in capacity status voltage_now current_now temp; do echo \"$f=$(cat $B/$f 2>/dev/null)\"; done; "
    "echo \"uptime=$(cut -d' ' -f1 /proc/uptime)\""
)
MICRO_THRESHOLD = 10_000  # raw current above this magnitude is in microamps


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse(output):
    raw = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    volt = _num(raw.get("voltage_now"))
    current = _num(raw.get("current_now"))
    temp = _num(raw.get("temp"))
    if current is not None and abs(current) > MICRO_THRESHOLD:
        current /= 1000
    return {
        "capacity": _num(raw.get("capacity")),
        "status": (raw.get("status") or "?").upper(),
        "volt": round(volt / 1e6, 3) if volt else None,
        "current_ma": round(current) if current is not None else None,
        "temp": round(temp / 10, 1) if temp is not None else None,
        "uptime_s": _num(raw.get("uptime")),
    }


def _read(host, as_root):
    # the script goes on stdin so it needs no quoting through ssh and su
    remote_shell = "su -c sh" if as_root else "sh"
    result = subprocess.run(["ssh", *SSH_OPTS, host, remote_shell], input=READ_CMD, capture_output=True,
                            text=True, timeout=SSH_TIMEOUT_S)
    if result.returncode != 0:
        lines = (result.stderr or "offline").strip().splitlines()
        raise RuntimeError(lines[-1][:80] if lines else "offline")
    return _parse(result.stdout)


def nodes_refresh():
    nodes = []
    for label, host, as_root in NODES:
        try:
            nodes.append({"name": label, "online": True, **_read(host, as_root)})
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
            nodes.append({"name": label, "online": False, "error": str(exc)[:80]})
    return {"ok": True, "nodes": nodes}

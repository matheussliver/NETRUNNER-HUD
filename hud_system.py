"""Laptop-side HUD feeds: media now playing (MPRIS) and system maintenance.

media_refresh / media_control talk to whatever MPRIS player is on the session bus
(Spotify, Firefox, VLC...). volume_state / volume_control drive the default PipeWire
output with wpctl. maint_refresh reports pending apt updates, failed
systemd units and free space per mounted filesystem.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import dbus
import psutil

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
MEDIA_ACTIONS = {"play-pause": "PlayPause", "next": "Next", "previous": "Previous"}
STATUS_RANK = {"Playing": 0, "Paused": 1, "Stopped": 2}
CMD_TIMEOUT_S = 30
MAX_MOUNTS = 4
SKIP_FSTYPES = {"squashfs", "tmpfs", "devtmpfs", "overlay", "vfat"}
SINK = "@DEFAULT_AUDIO_SINK@"
VOLUME_ACTIONS = {"set", "mute"}
VOLUME_TIMEOUT_S = 5
VOLUME_LINE = re.compile(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)(\s*\[MUTED\])?")
C_ENV = {**os.environ, "LANG": "C", "LC_ALL": "C"}  # wpctl prints "0,45" in pt_BR


def _players(bus):
    names = bus.list_names()
    return [str(n) for n in names if str(n).startswith(MPRIS_PREFIX)]


def _player_state(bus, name):
    props = dbus.Interface(bus.get_object(name, MPRIS_PATH), PROPS_IFACE)
    status = str(props.Get(PLAYER_IFACE, "PlaybackStatus"))
    meta = props.Get(PLAYER_IFACE, "Metadata")
    try:
        position_us = int(props.Get(PLAYER_IFACE, "Position"))
    except dbus.DBusException:
        position_us = None
    artists = meta.get("xesam:artist") or []
    length_us = meta.get("mpris:length")
    return {
        "player": name[len(MPRIS_PREFIX):].split(".")[0],
        "bus_name": name,
        "status": status,
        "title": str(meta.get("xesam:title") or "")[:80],
        "artist": ", ".join(str(a) for a in artists)[:60],
        "album": str(meta.get("xesam:album") or "")[:60],
        "length_s": int(length_us) / 1e6 if length_us else None,
        "position_s": position_us / 1e6 if position_us is not None else None,
    }


def _active_player(bus):
    states = []
    for name in _players(bus):
        try:
            states.append(_player_state(bus, name))
        except dbus.DBusException:
            continue
    if not states:
        return None
    return min(states, key=lambda s: STATUS_RANK.get(s["status"], 3))


def media_refresh():
    volume = volume_state()  # independent of the player: no player still has a volume
    state = _active_player(dbus.SessionBus())
    if state is None:
        return {"ok": True, "playing": None, "volume": volume}
    return {"ok": True, "playing": {k: v for k, v in state.items() if k != "bus_name"}, "volume": volume}


def parse_volume(out):
    """{'percent': 45, 'muted': False} from `wpctl get-volume` output, or None."""
    match = VOLUME_LINE.search(out)
    if match is None:
        return None
    return {"percent": round(float(match.group(1)) * 100), "muted": bool(match.group(2))}


def _wpctl(*args):
    result = subprocess.run(["wpctl", *args], capture_output=True, text=True, timeout=VOLUME_TIMEOUT_S, env=C_ENV)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "wpctl failed").strip().splitlines()
        raise RuntimeError(lines[-1][:120] if lines else "wpctl failed")
    return result.stdout


def parse_outputs(dump_text):
    """Audio sinks from `pw-dump` JSON: [{'name', 'label', 'id', 'default'}], default first."""
    try:
        objects = json.loads(dump_text)
    except ValueError as exc:
        raise RuntimeError("pw-dump output is not JSON") from exc
    if not isinstance(objects, list):
        raise RuntimeError("unexpected pw-dump output")
    default = None
    sinks = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        if obj.get("type") == "PipeWire:Interface:Metadata" and (obj.get("props") or {}).get("metadata.name") == "default":
            for entry in obj.get("metadata") or []:
                if entry.get("key") == "default.audio.sink" and isinstance(entry.get("value"), dict):
                    default = entry["value"].get("name")
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") == "Audio/Sink" and props.get("node.name"):
            sinks.append({"name": props["node.name"], "label": props.get("node.description") or props["node.name"],
                          "id": obj.get("id")})
    outputs = [{**sink, "default": sink["name"] == default} for sink in sinks]
    return sorted(outputs, key=lambda o: not o["default"])


def audio_outputs():
    result = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=VOLUME_TIMEOUT_S)
    if result.returncode != 0:
        lines = (result.stderr or "pw-dump failed").strip().splitlines()
        raise RuntimeError(lines[-1][:120] if lines else "pw-dump failed")
    return parse_outputs(result.stdout)


def set_audio_output(name):
    """Make the named sink the default output (streams without a fixed target follow it)."""
    if not isinstance(name, str) or not name:
        raise ValueError("output name required")
    # resolve the stable node name to the id it has right now: ids change when PipeWire restarts
    match = next((o for o in audio_outputs() if o["name"] == name), None)
    if match is None:
        raise ValueError(f"unknown output: {name[:60]}")
    _wpctl("set-default", str(match["id"]))
    return audio_outputs()


def volume_state():
    """Volume of the default output, or None if PipeWire cannot be asked."""
    try:
        return parse_volume(_wpctl("get-volume", SINK))
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        return None


def volume_control(action, percent=None):
    """'set' to an integer percent (0-100, unmutes) or toggle 'mute'; returns the new state."""
    if action not in VOLUME_ACTIONS:
        raise ValueError(f"unknown volume action: {action}")
    if action == "set":
        # type() rather than isinstance: JSON true would pass as the int 1
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError("percent must be an integer from 0 to 100")
        _wpctl("set-volume", SINK, f"{percent}%")
        _wpctl("set-mute", SINK, "0")
    else:
        _wpctl("set-mute", SINK, "toggle")
    return parse_volume(_wpctl("get-volume", SINK))


def media_control(action):
    method = MEDIA_ACTIONS.get(action)
    if method is None:
        raise ValueError(f"unknown media action: {action}")
    bus = dbus.SessionBus()
    state = _active_player(bus)
    if state is None:
        raise RuntimeError("no media player")
    player = dbus.Interface(bus.get_object(state["bus_name"], MPRIS_PATH), PLAYER_IFACE)
    getattr(player, method)()


def _apt_updates():
    out = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True,
                         timeout=CMD_TIMEOUT_S, env={**os.environ, "LANG": "C", "LC_ALL": "C"}).stdout
    lines = [l for l in out.splitlines() if "/" in l and "upgradable" in l]
    return len(lines), sum("-security" in l for l in lines)


def _failed_units(user):
    args = ["systemctl"] + (["--user"] if user else []) + ["--failed", "--no-legend", "--plain"]
    out = subprocess.run(args, capture_output=True, text=True, timeout=CMD_TIMEOUT_S).stdout
    return [line.split()[0] for line in out.splitlines() if line.strip()]


def _mounts():
    seen, mounts = set(), []
    for part in psutil.disk_partitions():
        if part.fstype in SKIP_FSTYPES or part.device in seen or part.mountpoint.startswith("/snap"):
            continue
        seen.add(part.device)
        usage = shutil.disk_usage(part.mountpoint)
        mounts.append({"mount": part.mountpoint, "free": usage.free, "total": usage.total,
                       "percent": round(usage.used / usage.total * 100, 1) if usage.total else 0})
    return mounts[:MAX_MOUNTS]


def maint_refresh():
    updates, security = _apt_updates()
    failed = _failed_units(False) + [f"user:{u}" for u in _failed_units(True)]
    return {
        "ok": True,
        "updates": updates,
        "security": security,
        "reboot_required": Path("/var/run/reboot-required").exists(),
        "failed_units": failed[:6],
        "failed_count": len(failed),
        "mounts": _mounts(),
    }

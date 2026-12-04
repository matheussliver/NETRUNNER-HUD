"""ATALHOS > CHAMADA: mute the microphone and turn the webcam off, for any call app.

The microphone is muted in PipeWire, so every app hears silence. The camera is turned
off below the apps: deploy/camera/netrunner-camera (run as root through a sudo rule that
allows only "on" and "off") de-authorizes the USB camera, so its light goes out and no
app can open it until it is turned back on.
"""
import subprocess
import time
from pathlib import Path

MIC = "@DEFAULT_AUDIO_SOURCE@"
CAMERA_HELPER = "/usr/local/sbin/netrunner-camera"
CAMERA_STATE = Path("/run/netrunner-camera")  # written by the helper: the cameras it turned off
SYSFS_VIDEO = Path("/sys/class/video4linux")
CMD_TIMEOUT_S = 10
CAMERA_SETTLE_S = 3.0  # the video devices take a moment to come back after "on"
CAMERA_POLL_S = 0.2
DEVICES = ("mic", "camera")


def _run(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=CMD_TIMEOUT_S)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or f"{args[0]} failed").strip().splitlines()
        raise RuntimeError(lines[-1][:120] if lines else f"{args[0]} failed")
    return result.stdout


def mic_muted():
    return "[MUTED]" in _run(["wpctl", "get-volume", MIC])


def set_mic(muted):
    _run(["wpctl", "set-mute", MIC, "1" if muted else "0"])
    return mic_muted()


def camera_state():
    """"on" (a video device exists), "off" (the helper turned it off) or "missing"."""
    if SYSFS_VIDEO.is_dir() and any(SYSFS_VIDEO.glob("video*")):
        return "on"
    try:
        if CAMERA_STATE.read_text().strip():
            return "off"
    except OSError:
        pass
    return "missing"


def set_camera(on):
    try:
        _run(["sudo", "-n", CAMERA_HELPER, "on" if on else "off"])
    except RuntimeError as exc:
        if str(exc).startswith("sudo:"):
            raise RuntimeError("falta a regra sudo da câmera (veja o README)") from exc
        raise
    expected = "on" if on else "off"
    deadline = time.monotonic() + CAMERA_SETTLE_S
    state = camera_state()
    while state != expected and time.monotonic() < deadline:
        time.sleep(CAMERA_POLL_S)
        state = camera_state()
    return state


def status():
    try:
        muted = mic_muted()
    except (RuntimeError, subprocess.TimeoutExpired, OSError):
        muted = None
    return {"mic_muted": muted, "camera": camera_state()}


def apply(body):
    """Handle {"device": "mic"|"camera", "off": bool}; ValueError for anything else."""
    if not isinstance(body, dict) or body.get("device") not in DEVICES or not isinstance(body.get("off"), bool):
        raise ValueError("bad request")
    if body["device"] == "mic":
        set_mic(muted=body["off"])
    else:
        set_camera(on=not body["off"])
    return status()

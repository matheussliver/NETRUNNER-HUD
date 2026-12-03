"""ATALHOS: lock, suspend, reboot or power off the laptop from the tablet.

Lock runs at once and reports failure to the tablet. Suspend, reboot and power off wait
a second so the HTTP reply reaches the tablet before the laptop goes away; their
failure can only be logged.
"""
import subprocess
import threading

QUICK_COMMANDS = {
    "lock": ["cinnamon-screensaver-command", "--lock"],
    "suspend": ["systemctl", "suspend"],
    "reboot": ["systemctl", "reboot"],
    "poweroff": ["systemctl", "poweroff"],
}
DEFERRED = frozenset({"suspend", "reboot", "poweroff"})
SUSPEND_DELAY_S = 1.0
CMD_TIMEOUT_S = 10


def _run(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=CMD_TIMEOUT_S)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or f"{args[0]} failed").strip().splitlines()
        raise RuntimeError(lines[-1][:120] if lines else f"{args[0]} failed")


def _run_logged(args):
    try:
        _run(args)
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
        print(f"quick action {' '.join(args)} failed: {exc}", flush=True)


def quick_action(action):
    """Run a whitelisted action; raises ValueError for unknown ones, RuntimeError if lock fails."""
    args = QUICK_COMMANDS.get(action) if isinstance(action, str) else None
    if args is None:
        raise ValueError(f"unknown quick action: {action}")
    if action in DEFERRED:
        threading.Timer(SUSPEND_DELAY_S, _run_logged, args=(args,)).start()
        return
    _run(args)

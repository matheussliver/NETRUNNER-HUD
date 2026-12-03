#!/usr/bin/env python3
"""Claude Code statusLine command.

Prints a short status line and saves the JSON Claude Code passes on stdin
(which includes the plan's rate_limits) so the Moto Z2 HUD can show it.
"""
import json
import os
import sys
import time
from pathlib import Path

SNAPSHOT = Path.home() / ".cache" / "motoz2-hud" / "claude-statusline.json"


def _save(data):
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if SNAPSHOT.parent.stat().st_mode & 0o077:
        SNAPSHOT.parent.chmod(0o700)  # the snapshot holds account details
    tmp = SNAPSHOT.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"saved_at": time.time(), "status": data}))
    os.replace(tmp, SNAPSHOT)


def _pct(limit):
    value = (limit or {}).get("used_percentage")
    return None if value is None else round(value)


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    try:
        _save(data)
    except OSError:
        pass  # the HUD is optional; never break the status line

    parts = [(data.get("model") or {}).get("display_name") or "Claude"]
    ctx = (data.get("context_window") or {}).get("used_percentage")
    if ctx is not None:
        parts.append(f"ctx {round(ctx)}%")
    limits = data.get("rate_limits") or {}
    for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
        pct = _pct(limits.get(key))
        if pct is not None:
            parts.append(f"{label} {pct}%")
    print(" · ".join(parts))


if __name__ == "__main__":
    main()

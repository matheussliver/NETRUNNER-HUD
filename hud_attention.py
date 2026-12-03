"""Agents waiting for the user (Claude Code, Antigravity), from the state file their hooks write.

The feed refreshes every second. on_new fires once per event newer than anything
seen so far, counting from HUD startup, so restarting the HUD never wakes the tablet.
"""
import json

from claude_attention import STATE_FILE

FIELDS = ("state", "project", "message", "at", "agent")


class AttentionFeed:
    def __init__(self, path=STATE_FILE, on_new=None):
        self._path = path
        self._on_new = on_new
        self._seen = self._newest(self._read())

    def _read(self):
        try:
            data = json.loads(self._path.read_text())
            sessions = data.get("sessions") if isinstance(data, dict) else None
            return sessions if isinstance(sessions, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _newest(sessions):
        return max((entry.get("at", 0) for entry in sessions.values()), default=0)

    def refresh(self):
        sessions = self._read()
        newest = self._newest(sessions)
        if newest > self._seen:
            self._seen = newest
            if self._on_new:
                self._on_new()
        listing = sorted(sessions.items(), key=lambda item: item[1].get("at", 0), reverse=True)
        return {"ok": True, "sessions": [{"id": sid, **{k: entry.get(k) for k in FIELDS}} for sid, entry in listing]}

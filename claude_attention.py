#!/usr/bin/env python3
"""Claude Code hook: records which sessions are waiting for the user, for the HUD.

Registered (async, no matcher) on Notification, Stop, PreToolUse, PostToolUse,
UserPromptSubmit and SessionEnd. It must never affect a session: it prints nothing
(UserPromptSubmit stdout would reach Claude's context) and always exits 0.

Only the project name, the state, the time and the short notification text are
stored, never prompts or replies: the HUD shows this on a wall panel.
"""
import fcntl
import json
import os
import sys
import time
from pathlib import Path

CACHE_DIR = Path.home() / ".cache" / "motoz2-hud"
STATE_FILE = CACHE_DIR / "claude-attention.json"
STALE_S = 12 * 3600  # a crashed session never sends SessionEnd
MESSAGE_MAX = 120
DISMISS_MAX = 50
NOTIFY_STATES = {
    "permission_prompt": "permission",
    "elicitation_dialog": "question",
    "elicitation_url_dialog": "question",
    "agent_needs_input": "question",
}
PROMPT_STATES = {"permission", "question"}


def private_dir(path):
    """Create `path` (or tighten it) so only this user can list or read what is inside."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)
    return path


def _classify(event):
    """('set', state, message), ('clear', states or None for all), or None to ignore."""
    name = event.get("hook_event_name")
    if name == "Notification":
        state = NOTIFY_STATES.get(event.get("notification_type"))
        return ("set", state, str(event.get("message") or "")[:MESSAGE_MAX]) if state else None
    if name == "Stop":
        return ("set", "done", "")
    if name == "PreToolUse":
        return ("set", "question", "") if event.get("tool_name") == "AskUserQuestion" else None
    if name == "PostToolUse":
        # a tool ran, so a prompt was answered; "done" is left alone because the last
        # PostToolUse of a turn can finish after that turn's Stop
        return ("clear", PROMPT_STATES)
    if name in ("UserPromptSubmit", "SessionEnd"):
        return ("clear", None)
    return None


def _project(event):
    title = event.get("session_title")
    if title:
        return str(title)[:40]
    return os.path.basename(str(event.get("cwd") or "").rstrip("/")) or "?"


def apply(sessions, event, now):
    """New session map after one hook event; `now` is when the hook process started."""
    return update(sessions, event.get("session_id"), _classify(event), _project(event), now, "claude")


def update(sessions, sid, action, project, now, agent):
    """Apply one classified action ('set', state, message) / ('clear', states) to a session.

    Shared by the Claude and Antigravity hooks, which write the same file.
    """
    kept = {key: entry for key, entry in sessions.items() if now - entry.get("at", 0) <= STALE_S}
    if not sid or action is None:
        return kept
    current = kept.get(sid)
    if current is not None and current.get("at", 0) > now:
        return kept  # this event started before the stored one: async hooks can finish out of order
    if action[0] == "set":
        _, state, message = action
        return {**kept, sid: {"state": state, "project": project, "message": message, "at": now, "agent": agent}}
    states = action[1]
    if current is not None and (states is None or current.get("state") in states):
        return {key: value for key, value in kept.items() if key != sid}
    return kept


def dismiss(sessions, items):
    """Drop the entries the HUD dismissed, each given as {"id", "at"}.

    Matching `at` too means a newer event of the same session, arriving after the
    alarm was shown, is kept and shows again.
    """
    gone = {(item["id"], item["at"]) for item in items}
    return {sid: entry for sid, entry in sessions.items() if (sid, entry.get("at")) not in gone}


def dismiss_items(items):
    """Remove dismissed entries from the state file. Raises ValueError on a malformed list."""
    if not isinstance(items, list) or not 0 < len(items) <= DISMISS_MAX:
        raise ValueError(f"items must be a list of 1 to {DISMISS_MAX}")
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str) or len(item["id"]) > 200
                or type(item.get("at")) not in (int, float)):
            raise ValueError("each item needs an id string and an at number")
    record(items, lambda sessions, _items, _now: dismiss(sessions, items), time.time())


def _load():
    try:
        data = json.loads(STATE_FILE.read_text())
        sessions = data.get("sessions") if isinstance(data, dict) else None
        return sessions if isinstance(sessions, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(sessions):
    tmp = STATE_FILE.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"sessions": sessions}))
    os.replace(tmp, STATE_FILE)


def record(event, apply_fn, now):
    """Load the state file under its lock, apply one event and save it if it changed."""
    private_dir(STATE_FILE.parent)
    with open(STATE_FILE.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # several sessions' hooks may run at once
        sessions = _load()
        updated = apply_fn(sessions, event, now)
        if updated != sessions:
            _save(updated)


def main():
    now = time.time()
    try:
        event = json.load(sys.stdin)
        if isinstance(event, dict):
            record(event, apply, now)
    except Exception:  # noqa: BLE001 - a hook must never disturb the session
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

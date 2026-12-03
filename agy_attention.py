#!/usr/bin/env python3
"""Antigravity (agy) hook: records conversations that finished and wait for the user, for the HUD.

Registered in ~/.gemini/config/hooks.json on Stop and PreInvocation. Antigravity hooks
run synchronously and must answer with a JSON object on stdout, so this always prints
{} (never a "continue" decision) and exits 0. It is never registered on PreToolUse,
whose required decision would change how tool calls are approved.

Antigravity has no hook for permission prompts or questions, so it can only report
"done". It writes the same state file as claude_attention.py, with agent "antigravity";
like that hook it stores only the project, state and time, never `lastUserInput`.
"""
import json
import os
import sys
import time

from claude_attention import record, update

ID_PREFIX = "agy:"  # keeps conversation ids apart from Claude session ids
SKIP_STOP = {"USER_CANCELED"}  # the user just pressed stop: they are at the keyboard


def _classify(event):
    name = event.get("hookEventName")
    if name == "Stop":
        if event.get("terminationReason") in SKIP_STOP:
            return ("clear", None)
        return ("set", "done", "terminou com erro" if event.get("terminationReason") == "ERROR" else "")
    if name in ("PreInvocation", "SessionStart"):
        return ("clear", None)  # the agent is working again
    return None


def _project(event):
    paths = event.get("workspacePaths")
    first = paths[0] if isinstance(paths, list) and paths else event.get("cwd")
    return os.path.basename(str(first or "").rstrip("/")) or "?"


def apply(sessions, event, now):
    conversation = event.get("conversationId")
    sid = f"{ID_PREFIX}{conversation}" if conversation else None
    return update(sessions, sid, _classify(event), _project(event), now, "antigravity")


def main():
    now = time.time()
    try:
        event = json.load(sys.stdin)
        if isinstance(event, dict):
            record(event, apply, now)
    except Exception:  # noqa: BLE001 - a hook must never disturb the agent
        pass
    sys.stdout.write("{}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

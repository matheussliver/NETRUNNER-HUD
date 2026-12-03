"""Claude Code usage feed for the HUD.

Sources (all local, nothing leaves the laptop):
- plan limits (5h / weekly): snapshot written by claude_statusline.py
- today's estimated cost: ECC cost tracker (~/.claude/metrics/costs.jsonl, cumulative per session)
- today's tokens and active sessions: Claude Code transcripts (~/.claude/projects/**/*.jsonl)
"""
import json
import time
from datetime import date, datetime
from pathlib import Path

CLAUDE_DIR = Path.home() / ".claude"
PROJECTS_DIR = CLAUDE_DIR / "projects"
COSTS_LOG = CLAUDE_DIR / "metrics" / "costs.jsonl"
STATUS_SNAPSHOT = Path.home() / ".cache" / "motoz2-hud" / "claude-statusline.json"
ACTIVE_WINDOW_S = 120
LIMITS_STALE_S = 6 * 3600


def _local_day(iso_ts):
    try:
        return datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).astimezone().date()
    except (AttributeError, ValueError):
        return None


def _limits():
    try:
        snap = json.loads(STATUS_SNAPSHOT.read_text())
    except (OSError, ValueError):
        return None
    status = snap.get("status") or {}
    raw = status.get("rate_limits") or {}
    limits = {}
    for key in ("five_hour", "seven_day"):
        item = raw.get(key)
        if item and item.get("used_percentage") is not None:
            limits[key] = {"pct": round(item["used_percentage"], 1), "resets_at": item.get("resets_at")}
    return {
        "age_s": int(time.time() - snap.get("saved_at", 0)),
        "model": (status.get("model") or {}).get("display_name"),
        **limits,
    }


def _cost_today(today):
    """Sum, per session, the growth of the cumulative estimate during today."""
    before, latest = {}, {}
    try:
        lines = COSTS_LOG.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        day = _local_day(entry.get("timestamp"))
        cost = entry.get("estimated_cost_usd") or 0.0
        session = entry.get("session_id")
        if day is None or session is None:
            continue
        if day < today:
            before[session] = cost
        elif day == today:
            latest[session] = cost
    return round(sum(cost - before.get(s, 0.0) for s, cost in latest.items()), 2)


class TranscriptTally:
    """Counts today's tokens, reading each transcript incrementally."""

    def __init__(self):
        self._day = None
        self._offsets = {}
        self._seen = set()
        self.output = 0
        self.total = 0

    def _reset(self, today):
        self._day, self._offsets, self._seen = today, {}, set()
        self.output = self.total = 0

    def _consume(self, line, today):
        if '"usage"' not in line:
            return
        try:
            entry = json.loads(line)
        except ValueError:
            return
        msg = entry.get("message") or {}
        usage = msg.get("usage")
        msg_id = msg.get("id")
        if not usage or not msg_id or msg_id in self._seen or _local_day(entry.get("timestamp")) != today:
            return
        self._seen.add(msg_id)
        out = usage.get("output_tokens") or 0
        self.output += out
        self.total += out + (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)

    def refresh(self, today):
        if today != self._day:
            self._reset(today)
        midnight = datetime.combine(today, datetime.min.time()).timestamp()
        now = time.time()
        active = 0
        for path in PROJECTS_DIR.rglob("*.jsonl"):
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_mtime < midnight:
                continue
            if "subagents" not in path.parts and now - stat.st_mtime < ACTIVE_WINDOW_S:
                active += 1
            offset = self._offsets.get(path, 0)
            if stat.st_size <= offset:
                continue
            with path.open("rb") as fh:
                fh.seek(offset)
                chunk = fh.read()
            complete = chunk.rfind(b"\n") + 1  # leave a half-written last line for next time
            for raw in chunk[:complete].splitlines():
                self._consume(raw.decode("utf-8", "replace"), today)
            self._offsets[path] = offset + complete
        return active


class ClaudeFeed:
    def __init__(self):
        self._tally = TranscriptTally()

    def refresh(self):
        today = date.today()
        active = self._tally.refresh(today)
        limits = _limits()
        return {
            "ok": True,
            "limits": limits if limits and limits["age_s"] < LIMITS_STALE_S else None,
            "model": limits.get("model") if limits else None,
            "cost_today": _cost_today(today),
            "tokens_today": self._tally.total,
            "output_today": self._tally.output,
            "active_sessions": active,
        }

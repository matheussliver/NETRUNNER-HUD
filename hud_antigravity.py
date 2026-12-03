"""Antigravity (agy) usage feed for the HUD, shaped like the Claude Code one.

Sources:
- plan limits (Gemini 5h / weekly) and extra AI credits: `agy -p /usage` and
  `agy -p /credits`. agy asks Google with its own sign-in; these commands make no
  model call and start no conversation. /usage runs every USAGE_EVERY_S, /credits hourly.
- today's tokens and active conversations: the local conversation databases of the
  CLI and the app (~/.gemini/antigravity*/conversations/*.db), read-only. Each model
  call is a step whose metadata (protobuf field 9) holds its token counts.

Antigravity on a Google AI plan has no per-token price, so there is no $ figure.
The account e-mail that agy prints in some places is never read or kept.
"""
import json
import sqlite3
import subprocess
import time
from datetime import date, datetime
from pathlib import Path

from claude_attention import private_dir

GEMINI_DIR = Path.home() / ".gemini"
AGY = Path.home() / ".local" / "bin" / "agy"
SETTINGS = GEMINI_DIR / "antigravity-cli" / "settings.json"
CONVERSATION_GLOB = "antigravity*/conversations/*.db"
USAGE_EVERY_S = 300
CREDITS_EVERY_S = 3600
# agy -p starts its own language server: run it in an empty folder, and point its log at
# one file it overwrites, or every run leaves a new log in ~/.gemini/antigravity-cli/log
AGY_HOME = Path.home() / ".cache" / "motoz2-hud"
AGY_CWD = AGY_HOME / "agy-cwd"
AGY_LOG = AGY_HOME / "agy-usage.log"
AGY_TIMEOUT_S = 30
ACTIVE_WINDOW_S = 120
QUOTA_GROUP = "Gemini Models"
QUOTA_KEYS = {"Five Hour": "five_hour", "Weekly": "seven_day"}
# ModelUsageStats fields inside a step's metadata
STEP_TIME, STEP_USAGE = 1, 9
USAGE_INPUT, USAGE_OUTPUT, USAGE_CACHED_INPUT = 2, 3, 5


# ---- protobuf wire format, just enough to read varints and nested messages ----

def _varint(buf, pos):
    result = shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if byte < 0x80:
            return result, pos
        shift += 7


def pb_fields(buf):
    """{field number: [values]} of one message: ints for varints, bytes for length-delimited."""
    fields, pos = {}, 0
    while pos < len(buf):
        key, pos = _varint(buf, pos)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 2:
            size, pos = _varint(buf, pos)
            value, pos = buf[pos:pos + size], pos + size
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            value, pos = buf[pos:pos + size], pos + size
        else:
            raise ValueError(f"unsupported wire type {wire}")
        if pos > len(buf):
            raise ValueError("truncated message")
        fields.setdefault(number, []).append(value)
    return fields


def step_usage(metadata):
    """(unix time, tokens) of one step, or None when the step is not a model call."""
    try:
        meta = pb_fields(metadata)
        if STEP_USAGE not in meta or STEP_TIME not in meta:
            return None
        usage = pb_fields(meta[STEP_USAGE][0])
        when = pb_fields(meta[STEP_TIME][0])[1][0]
    except (ValueError, IndexError, KeyError, TypeError):
        return None
    tokens = sum(usage.get(f, [0])[0] for f in (USAGE_INPUT, USAGE_CACHED_INPUT, USAGE_OUTPUT))
    return when, tokens


# ---- agy commands ----

def parse_usage(text):
    """{"five_hour": {"pct": used %, "resets_at": epoch}, "seven_day": ...} from `agy -p /usage`."""
    limits = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) != 4 or parts[0] != QUOTA_GROUP:
            continue
        key = next((k for label, k in QUOTA_KEYS.items() if label in parts[1]), None)
        try:
            remaining = float(parts[2].rstrip("%"))
            resets = datetime.fromisoformat(parts[3].replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if key:
            limits[key] = {"pct": round(100 - remaining, 1), "resets_at": resets if resets > 0 else None}
    return limits


def parse_credits(text):
    for line in text.splitlines():
        label, _, value = line.partition("\t")
        if label == "Remaining credits":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _agy(command):
    private_dir(AGY_HOME)
    AGY_CWD.mkdir(exist_ok=True)
    result = subprocess.run([str(AGY), "--log-file", str(AGY_LOG), "-p", command], capture_output=True, text=True,
                            timeout=AGY_TIMEOUT_S, cwd=AGY_CWD, stdin=subprocess.DEVNULL)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "agy failed").strip().splitlines()
        raise RuntimeError(lines[-1][:120] if lines else "agy failed")
    return result.stdout


def _model():
    try:
        model = json.loads(SETTINGS.read_text()).get("model")
    except (OSError, ValueError, AttributeError):
        return None
    return model.split(" (")[0] if isinstance(model, str) else None


class AntigravityFeed:
    def __init__(self, run=_agy, clock=time.time, conversations=None):
        self._run = run
        self._clock = clock
        self._conversations = conversations or (lambda: GEMINI_DIR.glob(CONVERSATION_GLOB))
        self._usage = None
        self._usage_at = None
        self._credits = None
        self._credits_at = None
        self._cache = {}  # db path -> (mtime, [(time, tokens)])

    def _due(self, last, every, now):
        return last is None or now - last >= every

    def _refresh_usage(self, now):
        # a failed call also waits its interval, so a broken agy is not run every few seconds
        if self._due(self._usage_at, USAGE_EVERY_S, now):
            self._usage_at = now
            try:
                self._usage = {"limits": parse_usage(self._run("/usage")), "at": now}
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                print(f"antigravity usage failed: {exc}", flush=True)
        if self._due(self._credits_at, CREDITS_EVERY_S, now):
            self._credits_at = now
            try:
                self._credits = parse_credits(self._run("/credits"))
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                print(f"antigravity credits failed: {exc}", flush=True)

    def _steps(self, path, mtime):
        cached = self._cache.get(path)
        if cached and cached[0] == mtime:
            return cached[1]
        steps = []
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
            try:
                for (metadata,) in db.execute("SELECT metadata FROM steps WHERE metadata IS NOT NULL"):
                    usage = step_usage(metadata)
                    if usage:
                        steps.append(usage)
            finally:
                db.close()
        except sqlite3.Error:
            return cached[1] if cached else []
        self._cache[path] = (mtime, steps)
        return steps

    def _today(self, now, today):
        tokens, active, seen = 0, 0, set()
        midnight = datetime.combine(today, datetime.min.time()).timestamp()
        for path in self._conversations():
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if mtime < midnight:
                continue
            seen.add(path)
            active += now - mtime <= ACTIVE_WINDOW_S
            tokens += sum(t for when, t in self._steps(path, mtime) if when >= midnight)
        # forget databases from earlier days or deleted ones, or the cache grows for as long as the HUD runs
        self._cache = {path: entry for path, entry in self._cache.items() if path in seen}
        return tokens, active

    def refresh(self, today=None):
        now = self._clock()
        self._refresh_usage(now)
        tokens, active = self._today(now, today or date.today())
        usage = self._usage or {}
        return {
            "ok": True,
            "model": _model(),
            "limits": usage.get("limits"),
            "limits_age_s": int(now - usage["at"]) if usage else None,
            "credits": self._credits,
            "tokens_today": tokens,
            "active_sessions": active,
        }

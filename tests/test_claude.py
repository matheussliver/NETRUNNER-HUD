"""CLAUDE::LINK feed: statusLine snapshot, today's cost and today's tokens."""
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import claude_statusline
import hud_claude

TODAY = date.today()


def iso(day, hour=12):
    """A UTC timestamp that falls on `day` in local time."""
    return datetime.combine(day, datetime.min.time()).replace(hour=hour).astimezone().isoformat()


class TempHomeTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)


class StatuslineTest(TempHomeTest):
    def run_statusline(self, stdin_text):
        snapshot = self.dir / "cache" / "claude-statusline.json"
        out = io.StringIO()
        with mock.patch.object(claude_statusline, "SNAPSHOT", snapshot), \
                mock.patch("sys.stdin", io.StringIO(stdin_text)), redirect_stdout(out):
            claude_statusline.main()
        return out.getvalue().strip(), snapshot

    def test_prints_model_context_and_limits_and_saves_snapshot(self):
        data = {"model": {"display_name": "Opus 5.5"}, "context_window": {"used_percentage": 41.4},
                "rate_limits": {"five_hour": {"used_percentage": 19.6}, "seven_day": {"used_percentage": 3}}}

        line, snapshot = self.run_statusline(json.dumps(data))

        self.assertEqual(line, "Opus 5.5 · ctx 41% · 5h 20% · 7d 3%")
        self.assertEqual(json.loads(snapshot.read_text())["status"], data)

    def test_minimal_input_falls_back_to_claude(self):
        line, _ = self.run_statusline("{}")

        self.assertEqual(line, "Claude")

    def test_invalid_json_prints_nothing_and_saves_nothing(self):
        line, snapshot = self.run_statusline("not json")

        self.assertEqual(line, "")
        self.assertFalse(snapshot.exists())

    def test_unwritable_cache_still_prints_status(self):
        with mock.patch.object(claude_statusline, "_save", side_effect=OSError("read-only")):
            line, _ = self.run_statusline('{"model": {"display_name": "Sonnet"}}')

        self.assertEqual(line, "Sonnet")


class LimitsTest(TempHomeTest):
    def test_reads_limits_and_model_from_snapshot(self):
        snap = self.dir / "snap.json"
        snap.write_text(json.dumps({"saved_at": time.time() - 30, "status": {
            "model": {"display_name": "Opus 5.5"},
            "rate_limits": {"five_hour": {"used_percentage": 12.34, "resets_at": 1800000000},
                            "seven_day": {"used_percentage": None}}}}))

        with mock.patch.object(hud_claude, "STATUS_SNAPSHOT", snap):
            limits = hud_claude._limits()

        self.assertEqual(limits["model"], "Opus 5.5")
        self.assertEqual(limits["five_hour"], {"pct": 12.3, "resets_at": 1800000000})
        self.assertNotIn("seven_day", limits)
        self.assertLess(limits["age_s"], 60)

    def test_missing_or_corrupt_snapshot_gives_none(self):
        corrupt = self.dir / "bad.json"
        corrupt.write_text("{")

        with mock.patch.object(hud_claude, "STATUS_SNAPSHOT", self.dir / "absent.json"):
            self.assertIsNone(hud_claude._limits())
        with mock.patch.object(hud_claude, "STATUS_SNAPSHOT", corrupt):
            self.assertIsNone(hud_claude._limits())


class CostTodayTest(TempHomeTest):
    def cost(self, entries):
        log = self.dir / "costs.jsonl"
        log.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in entries))
        with mock.patch.object(hud_claude, "COSTS_LOG", log):
            return hud_claude._cost_today(TODAY)

    def test_counts_only_growth_during_today_per_session(self):
        yesterday = TODAY - timedelta(days=1)
        entries = [
            {"timestamp": iso(yesterday), "session_id": "a", "estimated_cost_usd": 2.0},
            {"timestamp": iso(TODAY, 9), "session_id": "a", "estimated_cost_usd": 2.5},
            {"timestamp": iso(TODAY, 10), "session_id": "a", "estimated_cost_usd": 3.25},
            {"timestamp": iso(TODAY, 11), "session_id": "b", "estimated_cost_usd": 0.4},
        ]

        self.assertEqual(self.cost(entries), 1.65)

    def test_ignores_bad_lines_and_entries_without_session(self):
        entries = ["{broken", {"timestamp": iso(TODAY), "estimated_cost_usd": 9.0},
                   {"timestamp": "never", "session_id": "x", "estimated_cost_usd": 9.0},
                   {"timestamp": iso(TODAY), "session_id": "c", "estimated_cost_usd": 1.0}]

        self.assertEqual(self.cost(entries), 1.0)

    def test_missing_log_gives_none(self):
        with mock.patch.object(hud_claude, "COSTS_LOG", self.dir / "absent.jsonl"):
            self.assertIsNone(hud_claude._cost_today(TODAY))


def usage_line(msg_id, out, inp=0, cache=0, day=TODAY):
    return json.dumps({"timestamp": iso(day), "message": {"id": msg_id, "usage": {
        "output_tokens": out, "input_tokens": inp, "cache_creation_input_tokens": cache}}}) + "\n"


class TranscriptTallyTest(TempHomeTest):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(hud_claude, "PROJECTS_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tally = hud_claude.TranscriptTally()

    def test_counts_tokens_once_per_message_and_only_today(self):
        session = self.dir / "proj" / "s1.jsonl"
        session.parent.mkdir()
        session.write_text(usage_line("m1", 10, 100, 5) + usage_line("m1", 10, 100, 5)
                           + usage_line("old", 99, day=TODAY - timedelta(days=1))
                           + '{"type": "user"}\n' + '{"usage" broken\n')

        active = self.tally.refresh(TODAY)

        self.assertEqual((self.tally.output, self.tally.total), (10, 115))
        self.assertEqual(active, 1)

    def test_reads_incrementally_and_waits_for_complete_lines(self):
        session = self.dir / "s.jsonl"
        partial = usage_line("m2", 7)
        session.write_text(usage_line("m1", 3) + partial[:20])
        self.tally.refresh(TODAY)
        first = self.tally.output

        with session.open("a") as fh:
            fh.write(partial[20:])
        self.tally.refresh(TODAY)

        self.assertEqual((first, self.tally.output), (3, 10))

    def test_skips_old_files_and_subagents_do_not_count_as_active(self):
        old = self.dir / "old.jsonl"
        old.write_text(usage_line("x", 50))
        yesterday = time.time() - 2 * 86400
        os.utime(old, (yesterday, yesterday))
        sub = self.dir / "subagents" / "a.jsonl"
        sub.parent.mkdir()
        sub.write_text(usage_line("y", 4))

        active = self.tally.refresh(TODAY)

        self.assertEqual((active, self.tally.output), (0, 4))

    def test_new_day_resets_counts(self):
        (self.dir / "s.jsonl").write_text(usage_line("m1", 3))
        self.tally.refresh(TODAY)

        self.tally.refresh(TODAY + timedelta(days=1))

        self.assertEqual(self.tally.output, 0)


class ClaudeFeedTest(TempHomeTest):
    def test_drops_stale_limits_but_keeps_model(self):
        stale = {"age_s": hud_claude.LIMITS_STALE_S + 1, "model": "Opus"}
        with mock.patch.object(hud_claude, "PROJECTS_DIR", self.dir), \
                mock.patch.object(hud_claude, "_limits", return_value=stale), \
                mock.patch.object(hud_claude, "_cost_today", return_value=1.5):
            feed = hud_claude.ClaudeFeed().refresh()

        self.assertIsNone(feed["limits"])
        self.assertEqual((feed["model"], feed["cost_today"], feed["tokens_today"]), ("Opus", 1.5, 0))

    def test_fresh_limits_are_kept(self):
        fresh = {"age_s": 10, "model": "Opus", "five_hour": {"pct": 5, "resets_at": None}}
        with mock.patch.object(hud_claude, "PROJECTS_DIR", self.dir), \
                mock.patch.object(hud_claude, "_limits", return_value=fresh), \
                mock.patch.object(hud_claude, "_cost_today", return_value=None):
            feed = hud_claude.ClaudeFeed().refresh()

        self.assertEqual(feed["limits"], fresh)


if __name__ == "__main__":
    unittest.main()

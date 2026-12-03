"""AGY::LINK feed: agy /usage and /credits output, and tokens from the conversation databases."""
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import hud_antigravity as agy

USAGE_OUT = (
    "Gemini Models\tWeekly Limit Remaining\t87%\t2026-12-10T16:28:14Z\n"
    "Gemini Models\tFive Hour Limit Remaining\t40%\t2026-12-03T21:28:14Z\n"
    "Claude and GPT models\tWeekly Limit Remaining\t100%\t1970-01-01T00:00:00Z\n"
    "Claude and GPT models\tFive Hour Limit Remaining\t100%\t1970-01-01T00:00:00Z\n"
)
CREDITS_OUT = "Remaining credits\t250\nUpgrade\thttps://antigravity.google/g1-upgrade\n"
TODAY = date(2026, 12, 3)
NOON = datetime(2026, 12, 3, 12, 0).timestamp()


def varint(n):
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    return varint(number << 3 | 2) + varint(len(value)) + value


def step(when, inp=0, out=0, cached=0):
    usage = field(1, 1533) + field(2, inp) + field(3, out) + (field(5, cached) if cached else b"")
    return field(1, field(1, int(when)) + field(2, 5)) + field(3, 2) + field(9, usage)


def touch(path, when):
    os.utime(path, (when, when))


class ParseTest(unittest.TestCase):
    def test_usage_keeps_gemini_limits_as_used_percent(self):
        limits = agy.parse_usage(USAGE_OUT)

        self.assertEqual(limits["five_hour"]["pct"], 60.0)
        self.assertEqual(limits["seven_day"]["pct"], 13.0)
        self.assertEqual(limits["five_hour"]["resets_at"],
                         datetime.fromisoformat("2026-12-03T21:28:14+00:00").timestamp())

    def test_usage_ignores_garbage_and_epoch_zero_reset(self):
        text = "Gemini Models\tFive Hour Limit Remaining\t100%\t1970-01-01T00:00:00Z\nnoise\nGemini Models\tWeekly\tx%\t?\n"

        self.assertEqual(agy.parse_usage(text), {"five_hour": {"pct": 0.0, "resets_at": None}})

    def test_credits(self):
        self.assertEqual(agy.parse_credits(CREDITS_OUT), 250)
        self.assertIsNone(agy.parse_credits("Remaining credits\tmany\n"))
        self.assertIsNone(agy.parse_credits(""))

    def test_step_usage_sums_input_cached_and_output(self):
        self.assertEqual(agy.step_usage(step(NOON, inp=100, out=20, cached=1000)), (int(NOON), 1120))

    def test_steps_without_usage_or_broken_bytes_are_skipped(self):
        self.assertIsNone(agy.step_usage(field(1, field(1, 5)) + field(3, 4)))
        self.assertIsNone(agy.step_usage(b"\xff\xff\xff"))
        self.assertIsNone(agy.step_usage(field(9, b"\x0a\x05ab")))


class FeedTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.calls = []
        self.now = NOON + 60
        settings = mock.patch.object(agy, "SETTINGS", self.dir / "settings.json")
        settings.start()
        self.addCleanup(settings.stop)

    def run_agy(self, command):
        self.calls.append(command)
        return {"/usage": USAGE_OUT, "/credits": CREDITS_OUT}[command]

    def make_db(self, name, steps, mtime):
        path = self.dir / name
        db = sqlite3.connect(path)
        with db:
            db.execute("CREATE TABLE steps (idx integer, metadata blob)")
            db.executemany("INSERT INTO steps VALUES (?, ?)", list(enumerate(steps)))
        db.close()
        touch(path, mtime)
        return path

    def feed(self, run=None):
        return agy.AntigravityFeed(run=run or self.run_agy, clock=lambda: self.now,
                                   conversations=lambda: sorted(self.dir.glob("*.db")))

    def test_reports_limits_credits_tokens_and_model(self):
        (self.dir / "settings.json").write_text('{"model": "Gemini 4 Neon (Medium)"}')
        yesterday = datetime(2026, 12, 2, 23, 0).timestamp()
        self.make_db("a.db", [step(yesterday, inp=999), step(NOON, inp=100, out=5, cached=50), field(3, 1)], NOON + 30)
        self.make_db("old.db", [step(yesterday, inp=5000)], yesterday)

        result = self.feed().refresh(today=TODAY)

        self.assertEqual(result["model"], "Gemini 4 Neon")
        self.assertEqual(result["limits"]["five_hour"]["pct"], 60.0)
        self.assertEqual((result["credits"], result["tokens_today"], result["active_sessions"]), (250, 155, 1))

    def test_agy_runs_once_per_usage_interval(self):
        feed = self.feed()
        feed.refresh(today=TODAY)
        self.now += agy.USAGE_EVERY_S - 1
        feed.refresh(today=TODAY)
        self.now += 2
        feed.refresh(today=TODAY)

        self.assertEqual(self.calls, ["/usage", "/credits", "/usage"])
        self.now += agy.CREDITS_EVERY_S
        feed.refresh(today=TODAY)
        self.assertEqual(self.calls[3:], ["/usage", "/credits"])

    def test_failing_agy_keeps_tokens_and_waits_before_retrying(self):
        calls = []

        def broken(command):
            calls.append(command)
            raise subprocess.TimeoutExpired("agy", 30)

        feed = self.feed(run=broken)
        first = feed.refresh(today=TODAY)
        feed.refresh(today=TODAY)

        self.assertTrue(first["ok"])
        self.assertIsNone(first["limits"])
        self.assertEqual(calls, ["/usage", "/credits"])

    def test_database_is_read_again_only_when_it_changes(self):
        path = self.make_db("a.db", [step(NOON, inp=10)], NOON)
        feed = self.feed()
        with mock.patch.object(agy, "step_usage", wraps=agy.step_usage) as parse:
            feed.refresh(today=TODAY)
            feed.refresh(today=TODAY)
            self.assertEqual(parse.call_count, 1)
            db = sqlite3.connect(path)
            with db:
                db.execute("INSERT INTO steps VALUES (1, ?)", (step(NOON + 5, out=7),))
            db.close()
            touch(path, NOON + 10)
            self.assertEqual(feed.refresh(today=TODAY)["tokens_today"], 17)

    def test_cache_forgets_databases_from_earlier_days_and_deleted_ones(self):
        old = self.make_db("old.db", [step(NOON, inp=1)], NOON)
        gone = self.make_db("gone.db", [step(NOON, inp=1)], NOON)
        feed = self.feed()
        feed.refresh(today=TODAY)
        self.assertEqual(len(feed._cache), 2)

        gone.unlink()
        feed.refresh(today=date(2026, 12, 4))

        self.assertEqual(feed._cache, {})
        self.assertTrue(old.exists())

    def test_unreadable_database_counts_nothing(self):
        bad = self.dir / "bad.db"
        bad.write_bytes(b"not a database")
        touch(bad, NOON)

        self.assertEqual(self.feed().refresh(today=TODAY)["tokens_today"], 0)

    def test_missing_settings_gives_no_model(self):
        self.assertIsNone(self.feed().refresh(today=TODAY)["model"])


class AgyCommandTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, value in (("AGY_CWD", self.dir / "cwd"), ("AGY_LOG", self.dir / "agy.log")):
            patcher = mock.patch.object(agy, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_runs_print_mode_in_its_own_folder_with_one_log_file(self):
        ok = subprocess.CompletedProcess([], 0, stdout=USAGE_OUT, stderr="")
        with mock.patch.object(agy.subprocess, "run", return_value=ok) as run:
            self.assertEqual(agy._agy("/usage"), USAGE_OUT)

        self.assertEqual(run.call_args.args[0][1:], ["--log-file", str(self.dir / "agy.log"), "-p", "/usage"])
        self.assertEqual(run.call_args.kwargs["cwd"], self.dir / "cwd")
        self.assertTrue((self.dir / "cwd").is_dir())

    def test_raises_on_failure(self):
        bad = subprocess.CompletedProcess([], 2, stdout="", stderr="not signed in\n")
        with mock.patch.object(agy.subprocess, "run", return_value=bad), \
                self.assertRaisesRegex(RuntimeError, "not signed in"):
            agy._agy("/usage")


if __name__ == "__main__":
    unittest.main()

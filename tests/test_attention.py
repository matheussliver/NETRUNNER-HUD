"""CLAUDE aguardando: the hook script's state file, the HUD feed and the tablet wake."""
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import claude_attention
import hud_attention
import hud_screen

T = 1_800_000_000.0


def ev(name, sid="s1", cwd="/home/u/projetos/celular", **extra):
    return {"hook_event_name": name, "session_id": sid, "cwd": cwd, "transcript_path": "/x.jsonl", **extra}


class ApplyTest(unittest.TestCase):
    def test_permission_prompt_marks_session_with_project_and_message(self):
        state = claude_attention.apply({}, ev("Notification", notification_type="permission_prompt",
                                             message="Claude needs your permission to use Bash"), T)

        self.assertEqual(state, {"s1": {"state": "permission", "project": "celular",
                                        "message": "Claude needs your permission to use Bash", "at": T,
                                        "agent": "claude"}})

    def test_question_sources(self):
        for event in (ev("PreToolUse", tool_name="AskUserQuestion"),
                      ev("Notification", notification_type="elicitation_dialog", message="pick one"),
                      ev("Notification", notification_type="agent_needs_input", message="?")):
            with self.subTest(event=event["hook_event_name"]):
                self.assertEqual(claude_attention.apply({}, event, T)["s1"]["state"], "question")

    def test_stop_marks_done_without_storing_the_reply(self):
        state = claude_attention.apply({}, ev("Stop", last_assistant_message="secret answer", stop_hook_active=False), T)

        self.assertEqual(state["s1"]["state"], "done")
        self.assertNotIn("secret", json.dumps(state))

    def test_ignored_events_change_nothing(self):
        for event in (ev("Notification", notification_type="idle_prompt", message="waiting"),
                      ev("Notification", notification_type="auth_success", message="ok"),
                      ev("PreToolUse", tool_name="Bash"), ev("SessionStart"), {"hook_event_name": "Stop"}):
            with self.subTest(event=event):
                self.assertEqual(claude_attention.apply({}, event, T), {})

    def test_user_prompt_and_session_end_clear_everything(self):
        for name in ("UserPromptSubmit", "SessionEnd"):
            for kind in ("done", "permission", "question"):
                start = {"s1": {"state": kind, "project": "p", "message": "", "at": T}}
                with self.subTest(name=name, kind=kind):
                    self.assertEqual(claude_attention.apply(start, ev(name, prompt="hi"), T + 1), {})

    def test_post_tool_use_clears_prompts_but_never_done(self):
        for kind, expected in (("permission", {}), ("question", {})):
            start = {"s1": {"state": kind, "project": "p", "message": "", "at": T}}
            self.assertEqual(claude_attention.apply(start, ev("PostToolUse", tool_name="Bash"), T + 1), expected)
        done = {"s1": {"state": "done", "project": "p", "message": "", "at": T}}
        self.assertEqual(claude_attention.apply(done, ev("PostToolUse", tool_name="Bash"), T + 1), done)

    def test_late_clear_from_an_earlier_moment_is_dropped(self):
        # async hooks can finish out of order: a clear that started before the stored event loses
        stored = {"s1": {"state": "permission", "project": "p", "message": "", "at": T + 5}}

        self.assertEqual(claude_attention.apply(stored, ev("PostToolUse"), T + 4), stored)
        self.assertEqual(claude_attention.apply(stored, ev("UserPromptSubmit"), T + 4), stored)

    def test_sessions_are_independent_and_stale_ones_pruned(self):
        old = {"old": {"state": "done", "project": "a", "message": "", "at": T - claude_attention.STALE_S - 1},
               "s2": {"state": "done", "project": "b", "message": "", "at": T - 10}}

        state = claude_attention.apply(old, ev("Stop"), T)

        self.assertEqual(sorted(state), ["s1", "s2"])

    def test_project_prefers_session_title_and_message_is_trimmed(self):
        state = claude_attention.apply({}, ev("Notification", cwd="", session_title="HUD tablet",
                                             notification_type="permission_prompt", message="x" * 500), T)

        self.assertEqual(state["s1"]["project"], "HUD tablet")
        self.assertEqual(len(state["s1"]["message"]), claude_attention.MESSAGE_MAX)


class MainTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        patcher = mock.patch.object(claude_attention, "STATE_FILE", self.dir / "cache" / "claude-attention.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_hook(self, stdin_text):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin_text)), mock.patch("sys.stdout", out):
            code = claude_attention.main()
        return code, out.getvalue()

    def test_writes_state_silently_and_exits_zero(self):
        code, out = self.run_hook(json.dumps(ev("Stop")))

        saved = json.loads(claude_attention.STATE_FILE.read_text())
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(saved["sessions"]["s1"]["state"], "done")

    def test_bad_input_or_broken_file_still_exits_zero_and_prints_nothing(self):
        claude_attention.STATE_FILE.parent.mkdir(parents=True)
        claude_attention.STATE_FILE.write_text("{broken")

        for stdin_text in ("not json", "[]", json.dumps(ev("UserPromptSubmit", prompt="hi"))):
            with self.subTest(stdin=stdin_text):
                self.assertEqual(self.run_hook(stdin_text), (0, ""))

    def test_unwritable_cache_is_swallowed(self):
        with mock.patch.object(claude_attention, "_save", side_effect=OSError("read-only")):
            self.assertEqual(self.run_hook(json.dumps(ev("Stop"))), (0, ""))


class DismissTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        patcher = mock.patch.object(claude_attention, "STATE_FILE", self.dir / "claude-attention.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_drops_only_the_dismissed_moment(self):
        sessions = {"s1": {"state": "done", "at": T}, "agy:c1": {"state": "done", "at": T + 1},
                    "s2": {"state": "permission", "at": T + 9}}

        kept = claude_attention.dismiss(sessions, [{"id": "s1", "at": T}, {"id": "agy:c1", "at": T + 1},
                                                   {"id": "s2", "at": T}])

        self.assertEqual(kept, {"s2": {"state": "permission", "at": T + 9}})

    def test_dismissal_survives_a_reload_of_the_file(self):
        claude_attention.STATE_FILE.write_text(json.dumps({"sessions": {
            "agy:c1": {"state": "done", "project": "p", "message": "", "at": T, "agent": "antigravity"}}}))

        claude_attention.dismiss_items([{"id": "agy:c1", "at": T}])

        self.assertEqual(hud_attention.AttentionFeed(claude_attention.STATE_FILE).refresh()["sessions"], [])

    def test_rejects_malformed_items(self):
        for items in (None, [], "x", [{"id": 1, "at": T}], [{"id": "s1"}], [{"id": "s1", "at": "T"}],
                      [{"id": "s1", "at": True}], [{"id": "x" * 201, "at": T}],
                      [{"id": "s", "at": T}] * (claude_attention.DISMISS_MAX + 1)):
            with self.subTest(items=str(items)[:40]), self.assertRaises(ValueError):
                claude_attention.dismiss_items(items)


class PrivateDirTest(unittest.TestCase):
    def test_creates_and_tightens_the_cache_folder(self):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, base, True)
        loose = base / "loose"
        loose.mkdir(mode=0o775)
        loose.chmod(0o775)

        claude_attention.private_dir(base / "new" / "dir")
        claude_attention.private_dir(loose)

        self.assertEqual((base / "new" / "dir").stat().st_mode & 0o777, 0o700)
        self.assertEqual(loose.stat().st_mode & 0o777, 0o700)


class FeedTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = self.dir / "claude-attention.json"

    def write(self, sessions):
        self.path.write_text(json.dumps({"sessions": sessions}))

    def test_lists_newest_first(self):
        self.write({"a": {"state": "done", "project": "x", "message": "", "at": T},
                    "b": {"state": "permission", "project": "y", "message": "m", "at": T + 5}})

        result = hud_attention.AttentionFeed(self.path).refresh()

        self.assertEqual([s["id"] for s in result["sessions"]], ["b", "a"])
        self.assertEqual(result["sessions"][0]["state"], "permission")

    def test_missing_or_broken_file_lists_nothing(self):
        self.assertEqual(hud_attention.AttentionFeed(self.path).refresh()["sessions"], [])
        self.path.write_text("{")
        self.assertEqual(hud_attention.AttentionFeed(self.path).refresh()["sessions"], [])

    def test_wakes_only_for_events_newer_than_startup(self):
        self.write({"a": {"state": "done", "project": "x", "message": "", "at": T}})
        woke = []
        feed = hud_attention.AttentionFeed(self.path, on_new=lambda: woke.append(1))

        feed.refresh()
        self.write({"a": {"state": "done", "project": "x", "message": "", "at": T},
                    "b": {"state": "question", "project": "y", "message": "", "at": T + 9}})
        feed.refresh()
        feed.refresh()

        self.assertEqual(len(woke), 1)

    def test_a_cleared_session_does_not_wake(self):
        self.write({"a": {"state": "done", "project": "x", "message": "", "at": T}})
        woke = []
        feed = hud_attention.AttentionFeed(self.path, on_new=lambda: woke.append(1))
        self.write({})

        feed.refresh()

        self.assertEqual(woke, [])


class FakeTimer:
    made = []

    def __init__(self, delay, fn):
        self.delay, self.fn, self.cancelled, self.started = delay, fn, False, False
        FakeTimer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


class AttentionWakeTest(unittest.TestCase):
    def setUp(self):
        FakeTimer.made = []
        self.sent = []
        self.locked = True
        self.sync = hud_screen.ScreenSync(send=self.sent.append, is_locked=lambda: self.locked,
                                          inhibitor=mock.Mock(), timer=FakeTimer)
        self.sync.on_lock_changed(True)
        self.sent.clear()

    def test_wakes_while_locked_and_sleeps_after_the_hold(self):
        self.sync.wake_for_attention()
        timer = FakeTimer.made[-1]

        self.assertEqual(self.sent, [True])
        self.assertEqual((timer.delay, timer.started), (hud_screen.ATTENTION_HOLD_S, True))
        timer.fn()
        self.assertEqual(self.sent, [True, False])

    def test_unlocking_during_the_hold_keeps_the_screen_on(self):
        self.sync.wake_for_attention()
        self.locked = False
        self.sync.on_lock_changed(False)

        FakeTimer.made[-1].fn()

        self.assertEqual(self.sent, [True])

    def test_a_new_event_restarts_the_hold(self):
        self.sync.wake_for_attention()
        first = FakeTimer.made[-1]
        self.sync.wake_for_attention()

        self.assertTrue(first.cancelled)
        self.assertEqual(len(FakeTimer.made), 2)
        self.assertEqual(self.sent, [True])

    def test_nothing_happens_while_unlocked(self):
        self.locked = False

        self.sync.wake_for_attention()

        self.assertEqual((self.sent, FakeTimer.made), ([], []))

    def test_module_hook_is_a_no_op_before_start(self):
        with mock.patch.object(hud_screen, "_sync", None):
            hud_screen.wake_for_attention()


if __name__ == "__main__":
    unittest.main()

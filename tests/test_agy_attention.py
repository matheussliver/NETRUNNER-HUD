"""Antigravity hook: same state file as Claude's, only "done", always answers {}."""
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agy_attention
import claude_attention
import hud_attention

T = 1_800_000_000.0


def ev(name, conv="c1", **extra):
    return {"hookEventName": name, "conversationId": conv, "workspacePaths": ["/home/u/projetos/site"],
            "cwd": "/home/u/projetos/site/sub", "lastUserInput": "segredo do usuário", "modelName": "auto", **extra}


class ApplyTest(unittest.TestCase):
    def test_stop_marks_done_with_project_and_agent(self):
        state = agy_attention.apply({}, ev("Stop", terminationReason="NO_TOOL_CALL", fullyIdle=True), T)

        self.assertEqual(state, {"agy:c1": {"state": "done", "project": "site", "message": "", "at": T,
                                            "agent": "antigravity"}})

    def test_error_stop_says_so(self):
        state = agy_attention.apply({}, ev("Stop", terminationReason="ERROR", error="boom"), T)

        self.assertEqual(state["agy:c1"]["message"], "terminou com erro")

    def test_user_cancel_and_new_invocation_clear(self):
        start = {"agy:c1": {"state": "done", "project": "p", "message": "", "at": T, "agent": "antigravity"}}
        for event in (ev("Stop", terminationReason="USER_CANCELED"), ev("PreInvocation", invocationNum=1),
                      ev("SessionStart")):
            with self.subTest(event=event["hookEventName"]):
                self.assertEqual(agy_attention.apply(start, event, T + 1), {})

    def test_never_stores_the_user_prompt(self):
        state = agy_attention.apply({}, ev("Stop", terminationReason="NO_TOOL_CALL"), T)

        self.assertNotIn("segredo", json.dumps(state))

    def test_project_falls_back_to_cwd_and_tool_events_are_ignored(self):
        event = ev("Stop", terminationReason="NO_TOOL_CALL", workspacePaths=[])
        self.assertEqual(agy_attention.apply({}, event, T)["agy:c1"]["project"], "sub")
        self.assertEqual(agy_attention.apply({}, ev("PostToolUse"), T), {})
        self.assertEqual(agy_attention.apply({}, {"hookEventName": "Stop"}, T), {})

    def test_claude_sessions_are_left_alone(self):
        claude = {"s1": {"state": "permission", "project": "x", "message": "", "at": T, "agent": "claude"}}

        state = agy_attention.apply(claude, ev("PreInvocation"), T + 1)

        self.assertEqual(state, claude)


class MainTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        patcher = mock.patch.object(claude_attention, "STATE_FILE", self.dir / "claude-attention.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_hook(self, stdin_text):
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin_text)), mock.patch("sys.stdout", out):
            code = agy_attention.main()
        return code, out.getvalue()

    def test_answers_empty_object_and_writes_the_shared_file(self):
        code, out = self.run_hook(json.dumps(ev("Stop", terminationReason="NO_TOOL_CALL")))

        self.assertEqual((code, json.loads(out)), (0, {}))
        feed = hud_attention.AttentionFeed(claude_attention.STATE_FILE).refresh()
        self.assertEqual([(s["id"], s["agent"]) for s in feed["sessions"]], [("agy:c1", "antigravity")])

    def test_bad_input_still_answers_empty_object(self):
        for stdin_text in ("not json", "[]", ""):
            with self.subTest(stdin=stdin_text):
                code, out = self.run_hook(stdin_text)
                self.assertEqual((code, json.loads(out)), (0, {}))

    def test_unwritable_cache_still_answers(self):
        with mock.patch.object(claude_attention, "_save", side_effect=OSError("read-only")):
            code, out = self.run_hook(json.dumps(ev("Stop", terminationReason="NO_TOOL_CALL")))

        self.assertEqual((code, json.loads(out)), (0, {}))


if __name__ == "__main__":
    unittest.main()

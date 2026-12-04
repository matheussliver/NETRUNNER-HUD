"""Slow feeds: Docker, GitHub and the background refresh loop."""
import json
import subprocess
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import hud_integrations

class RunTest(unittest.TestCase):
    def test_returns_stdout_or_raises_last_error_line(self):
        self.assertEqual(hud_integrations._run(["echo", "hi"]), "hi\n")
        with self.assertRaisesRegex(RuntimeError, "boom"):
            hud_integrations._run(["sh", "-c", "echo first >&2; echo boom >&2; exit 3"])
        with self.assertRaisesRegex(RuntimeError, "command failed"):
            hud_integrations._run(["false"])


class DockerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def sockets(self, *names):
        paths = {}
        for name in names:
            path = self.tmp / name
            path.touch()
            paths[name] = str(path)
        return mock.patch.object(hud_integrations, "DOCKER_SOCKETS", {**paths, "gone": str(self.tmp / "absent")})

    def test_lists_running_containers_first(self):
        rows = [{"Names": "zeta", "State": "exited", "Status": "Exited (0)"},
                {"Names": "alpha", "State": "running", "Status": "Up 2 hours"}]
        out = "\n".join(json.dumps(r) for r in rows)

        def fake_run(args):
            if "broken" in args[2]:
                raise RuntimeError("cannot connect")
            return out

        with self.sockets("engine", "broken"), mock.patch.object(hud_integrations, "_run", side_effect=fake_run):
            result = hud_integrations.docker_refresh()

        self.assertEqual(result["sources"], ["engine"])
        self.assertEqual([c["name"] for c in result["containers"]], ["alpha", "zeta"])
        self.assertEqual((result["running"], result["total"]), (1, 2))

    def test_offline_when_no_socket_answers(self):
        with self.sockets():
            self.assertEqual(hud_integrations.docker_refresh(), {"ok": False, "error": "docker offline"})


class GithubTest(unittest.TestCase):
    def test_summarises_prs_reviews_and_notifications(self):
        graph = {"data": {"viewer": {"login": "dev", "pullRequests": {"totalCount": 5, "nodes": [
            {"number": 7, "title": "feat: x", "repository": {"name": "HUD"},
             "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]}},
            {"number": 8, "title": "wip", "repository": {"name": "other"}, "commits": {"nodes": []}}]}},
            "reviews": {"issueCount": 2}}}
        with mock.patch.object(hud_integrations, "_run", side_effect=[json.dumps(graph), "3\n"]):
            result = hud_integrations.github_refresh()

        self.assertEqual((result["login"], result["notifications"], result["review_requests"]), ("dev", 3, 2))
        self.assertEqual([(p["number"], p["ci"]) for p in result["prs"]], [(7, "SUCCESS"), (8, "NONE")])
        self.assertEqual(result["open_prs"], 5)


class StopLoop(Exception):
    pass


class IntegrationsTest(unittest.TestCase):
    def run_loop_once(self, fn):
        feeds = hud_integrations.Integrations()
        with mock.patch.object(hud_integrations.time, "sleep", side_effect=StopLoop):
            with self.assertRaises(StopLoop):
                feeds._loop("docker", fn, 10)
        return feeds.snapshot()["docker"]

    def test_loop_stores_result_with_timestamp(self):
        value = self.run_loop_once(lambda: {"ok": True})

        self.assertTrue(value["ok"])
        self.assertIn("updated", value)

    def test_loop_turns_exceptions_into_error_state(self):
        def broken():
            raise subprocess.TimeoutExpired("docker", 20)

        value = self.run_loop_once(broken)

        self.assertFalse(value["ok"])
        self.assertIn("timed out", value["error"])

    def test_start_spawns_one_thread_per_feed(self):
        feeds = hud_integrations.Integrations()
        with mock.patch.object(hud_integrations.threading, "Thread") as thread:
            feeds.start()

        self.assertEqual(thread.call_count, len(feeds._feeds))
        self.assertEqual(set(feeds.snapshot()), {"docker", "github", "claude", "media", "maint", "nodes", "attention",
                                                  "antigravity", "privacy"})



class PrivacyFeedTest(unittest.TestCase):
    def test_reports_mic_and_camera_state(self):
        with mock.patch.object(hud_integrations.hud_privacy, "status", return_value={"mic_muted": True, "camera": "off"}):
            self.assertEqual(hud_integrations.privacy_refresh(), {"ok": True, "mic_muted": True, "camera": "off"})

if __name__ == "__main__":
    unittest.main()

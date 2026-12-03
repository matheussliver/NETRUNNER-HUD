"""Guard rails of hud_kill: who may be killed from the HUD, and how."""
import os
import subprocess
import sys
import time
import unittest

import psutil

import hud_kill
from hud_kill import KillRefused, describe_processes, kill_process, refusal_reason

IGNORE_TERM = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); time.sleep(60)"


def spawn(*args):
    return subprocess.Popen(args, stdout=subprocess.PIPE, text=True)


class KillProcessTest(unittest.TestCase):
    def setUp(self):
        self.children = []

    def tearDown(self):
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait()
            if child.stdout:
                child.stdout.close()

    def _sleeper(self):
        child = spawn("sleep", "60")
        self.children.append(child)
        return child

    def test_term_stops_own_process(self):
        child = self._sleeper()

        result = kill_process(child.pid, "sleep", "TERM")

        self.assertEqual(result, {"pid": child.pid, "name": "sleep", "signal": "TERM", "alive": False})

    def test_term_reports_survivor_and_kill_finishes_it(self):
        child = spawn(sys.executable, "-c", IGNORE_TERM)
        self.children.append(child)
        child.stdout.readline()  # wait until the TERM handler is installed
        name = psutil.Process(child.pid).name()

        survived = kill_process(child.pid, name, "TERM")
        killed = kill_process(child.pid, name, "KILL")

        self.assertTrue(survived["alive"])
        self.assertFalse(killed["alive"])

    def test_refuses_recycled_pid_with_another_name(self):
        child = self._sleeper()

        with self.assertRaisesRegex(KillRefused, "agora é sleep"):
            kill_process(child.pid, "firefox", "TERM")
        self.assertIsNone(child.poll())

    def test_refuses_process_of_another_user(self):
        with self.assertRaisesRegex(KillRefused, "outro usuário"):
            kill_process(1, psutil.Process(1).name(), "TERM")

    def test_refuses_protected_name(self):
        child = spawn("sh", "-c", "sleep 60; true")
        self.children.append(child)
        time.sleep(0.1)

        with self.assertRaisesRegex(KillRefused, "sh é protegido"):
            kill_process(child.pid, "sh", "TERM")
        self.assertIsNone(child.poll())

    def test_refuses_the_hud_itself(self):
        me = psutil.Process()

        with self.assertRaisesRegex(KillRefused, "protegido"):
            kill_process(me.pid, me.name(), "KILL")

    def test_reports_process_that_already_ended(self):
        child = self._sleeper()
        child.kill()
        child.wait()

        with self.assertRaisesRegex(KillRefused, "já terminou"):
            kill_process(child.pid, "sleep", "TERM")

    def test_rejects_unknown_signal(self):
        child = self._sleeper()

        with self.assertRaises(ValueError):
            kill_process(child.pid, "sleep", "HUP")
        self.assertIsNone(child.poll())


class DescribeProcessesTest(unittest.TestCase):
    def test_describes_own_process_and_marks_refusals(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)

        rows = describe_processes([(child.pid, 1.5, 4 * 2**20), (os.getpid(), 0.0, 2**20), (1, 0.0, 2**20)])
        by_pid = {row["pid"]: row for row in rows}

        self.assertEqual(by_pid[child.pid]["name"], "sleep")
        self.assertEqual(by_pid[child.pid]["mem_mb"], 4)
        self.assertEqual(by_pid[child.pid]["cmdline"], "sleep 60")
        self.assertIsNone(by_pid[child.pid]["refused"])
        self.assertIn("protegido", by_pid[os.getpid()]["refused"])
        self.assertEqual(by_pid[1]["refused"], "processo de outro usuário")

    def test_skips_processes_that_vanished(self):
        child = subprocess.Popen(["sleep", "60"])
        child.kill()
        child.wait()

        self.assertEqual(describe_processes([(child.pid, 0.0, 0)]), [])

    def test_refusal_reason_allows_plain_own_process(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)

        self.assertIsNone(refusal_reason(psutil.Process(child.pid)))



class MaskCmdlineTest(unittest.TestCase):
    def test_hides_secret_values(self):
        cases = {
            ("tool", "--token", "s3cr3t", "--verbose"): "tool --token ••• --verbose",
            ("tool", "--api-key=AAA"): "tool --api-key=•••",
            ("env", "GITHUB_TOKEN=ghp_x", "run"): "env GITHUB_TOKEN=••• run",
            ("curl", "-H", "Authorization: Bearer abc123", "https://x"): "curl -H Authorization: Bearer ••• https://x",
            ("curl", "-H", "Authorization: Bearer", "abc123"): "curl -H Authorization: Bearer •••",
            ("git", "clone", "https://user:pw@host/repo"): "git clone https://user:•••@host/repo",
            ("mysql", "--password", "hunter2"): "mysql --password •••",
        }
        for args, expected in cases.items():
            with self.subTest(args=args):
                self.assertEqual(hud_kill.mask_cmdline(list(args)), expected)

    def test_leaves_ordinary_arguments_alone(self):
        args = ["python3", "app.py", "--port", "8080", "--verbose", "-m", "http.server", "https://host/path"]

        self.assertEqual(hud_kill.mask_cmdline(args), " ".join(args))

    def test_a_flag_followed_by_another_flag_hides_nothing(self):
        self.assertEqual(hud_kill.mask_cmdline(["x", "--token", "--debug"]), "x --token --debug")


if __name__ == "__main__":
    unittest.main()

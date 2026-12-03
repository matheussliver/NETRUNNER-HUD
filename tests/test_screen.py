"""Tablet screen follows the laptop: off on lock, suspend or shutdown; on at unlock."""
import subprocess
import unittest
from unittest import mock

import hud_screen


class FakeInhibitor:
    def __init__(self):
        self.taken = 0
        self.released = 0

    def take(self):
        self.taken += 1

    def release(self):
        self.released += 1


class ScreenSyncTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.locked = False
        self.inhibitor = FakeInhibitor()
        self.sync = hud_screen.ScreenSync(send=self.sent.append, is_locked=lambda: self.locked,
                                          inhibitor=self.inhibitor)

    def test_lock_turns_screen_off_and_unlock_turns_it_on(self):
        self.sync.on_lock_changed(True)
        self.sync.on_lock_changed(False)

        self.assertEqual(self.sent, [False, True])

    def test_repeated_signals_send_once(self):
        self.sync.on_lock_changed(True)
        self.sync.on_lock_changed(True)

        self.assertEqual(self.sent, [False])

    def test_suspend_turns_screen_off_then_releases_the_delay(self):
        self.sync.on_prepare_for_sleep(True)

        self.assertEqual(self.sent, [False])
        self.assertEqual(self.inhibitor.released, 1)

    def test_resume_takes_the_delay_again_and_waits_for_unlock(self):
        self.sync.on_prepare_for_sleep(True)
        self.locked = True

        self.sync.on_prepare_for_sleep(False)

        self.assertEqual(self.sent, [False])
        self.assertEqual(self.inhibitor.taken, 1)

    def test_resume_without_lock_screen_turns_screen_on(self):
        self.sync.on_prepare_for_sleep(True)
        self.locked = False

        self.sync.on_prepare_for_sleep(False)

        self.assertEqual(self.sent, [False, True])

    def test_shutdown_turns_screen_off_and_releases_the_delay(self):
        self.sync.on_prepare_for_shutdown(True)

        self.assertEqual(self.sent, [False])
        self.assertEqual(self.inhibitor.released, 1)

    def test_failed_send_is_retried_on_the_next_signal(self):
        attempts = []

        def flaky(on):
            attempts.append(on)
            if len(attempts) == 1:
                raise RuntimeError("tablet offline")

        sync = hud_screen.ScreenSync(send=flaky, is_locked=lambda: False, inhibitor=FakeInhibitor())
        sync.on_lock_changed(True)
        sync.on_lock_changed(True)

        self.assertEqual(attempts, [False, False])

    def test_suspend_still_releases_the_delay_when_the_tablet_is_offline(self):
        def offline(_on):
            raise subprocess.TimeoutExpired("ssh", 4)

        sync = hud_screen.ScreenSync(send=offline, is_locked=lambda: False, inhibitor=self.inhibitor)
        sync.on_prepare_for_sleep(True)

        self.assertEqual(self.inhibitor.released, 1)


class ParseSignalTest(unittest.TestCase):
    def test_reads_lock_suspend_and_shutdown_lines(self):
        parse = hud_screen.parse_signal

        self.assertEqual(parse("/org/cinnamon/ScreenSaver: org.cinnamon.ScreenSaver.ActiveChanged (true,)\n"),
                         ("ActiveChanged", True))
        self.assertEqual(parse("/org/freedesktop/login1: org.freedesktop.login1.Manager.PrepareForSleep (false,)"),
                         ("PrepareForSleep", False))
        self.assertEqual(parse("/org/freedesktop/login1: org.freedesktop.login1.Manager.PrepareForShutdown (true,)"),
                         ("PrepareForShutdown", True))

    def test_ignores_other_lines(self):
        for line in ("Monitoring signals on object /org/cinnamon/ScreenSaver owned by org.cinnamon.ScreenSaver",
                     "The name org.cinnamon.ScreenSaver is owned by :1.701",
                     "/org/freedesktop/login1: org.freedesktop.login1.Manager.SessionNew ('3', objectpath '/x')",
                     ""):
            self.assertIsNone(hud_screen.parse_signal(line))


class FakeProc:
    def __init__(self, lines):
        self.stdout = iter(lines)

    def wait(self):
        return 0


class WatchTest(unittest.TestCase):
    def test_dispatches_each_signal_and_restarts_the_monitor(self):
        got = []
        runs = [FakeProc(["Monitoring signals on object /x owned by y\n",
                          "/x: a.b.ActiveChanged (true,)\n", "/x: a.b.ActiveChanged (false,)\n"]),
                FakeProc(["/x: a.b.PrepareForSleep (true,)\n"])]

        class Stop(Exception):
            pass

        sleeps = []

        def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 2:
                raise Stop

        handlers = {"ActiveChanged": lambda v: got.append(("lock", v)),
                    "PrepareForSleep": lambda v: got.append(("sleep", v))}
        with mock.patch.object(hud_screen.subprocess, "Popen", side_effect=runs) as popen, \
                mock.patch.object(hud_screen.time, "sleep", side_effect=fake_sleep), self.assertRaises(Stop):
            hud_screen.watch(["gdbus", "monitor"], handlers)

        self.assertEqual(got, [("lock", True), ("lock", False), ("sleep", True)])
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(sleeps, [hud_screen.MONITOR_RESTART_S] * 2)

    def test_a_failing_handler_does_not_stop_the_watch(self):
        got = []

        def broken(_value):
            raise RuntimeError("boom")

        class Stop(Exception):
            pass

        handlers = {"ActiveChanged": broken, "PrepareForSleep": got.append}
        run = FakeProc(["/x: a.ActiveChanged (true,)\n", "/x: a.PrepareForSleep (true,)\n"])
        with mock.patch.object(hud_screen.subprocess, "Popen", return_value=run), \
                mock.patch.object(hud_screen.time, "sleep", side_effect=Stop), self.assertRaises(Stop):
            hud_screen.watch(["gdbus"], handlers)

        self.assertEqual(got, [True])

    def test_missing_gdbus_waits_and_retries(self):
        class Stop(Exception):
            pass

        with mock.patch.object(hud_screen.subprocess, "Popen", side_effect=FileNotFoundError("gdbus")), \
                mock.patch.object(hud_screen.time, "sleep", side_effect=Stop) as sleep, self.assertRaises(Stop):
            hud_screen.watch(["gdbus"], {})

        sleep.assert_called_once_with(hud_screen.MONITOR_RESTART_S)


class TabletCommandTest(unittest.TestCase):
    def test_sends_sleep_and_wake_keyevents_as_root_over_ssh(self):
        ok = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with mock.patch.object(hud_screen.subprocess, "run", return_value=ok) as run:
            hud_screen.tablet_screen(False)
            hud_screen.tablet_screen(True)

        off, on = (call.args[0] for call in run.call_args_list)
        # `input` takes ~3 s to start on the tablet, so it runs detached and ssh returns at once
        self.assertEqual(off[-2:], ["tabletp550", "su -c 'input keyevent KEYCODE_SLEEP' </dev/null >/dev/null 2>&1 &"])
        self.assertEqual(on[-1], "su -c 'input keyevent KEYCODE_WAKEUP; " + hud_screen.REJACK + "' </dev/null >/dev/null 2>&1 &")
        self.assertLessEqual(run.call_args.kwargs["timeout"], hud_screen.SEND_TIMEOUT_S)

    def test_wake_taps_jack_in_only_when_chrome_left_fullscreen(self):
        self.assertIn("mTopIsFullscreen=false", hud_screen.REJACK)
        self.assertIn("&& input tap", hud_screen.REJACK)
        self.assertNotIn("KEYCODE_SLEEP", hud_screen.REJACK)

    def test_ssh_failure_raises(self):
        failed = subprocess.CompletedProcess([], 255, stdout="", stderr="ssh: connect to host: No route\n")
        with mock.patch.object(hud_screen.subprocess, "run", return_value=failed), \
                self.assertRaisesRegex(RuntimeError, "No route"):
            hud_screen.tablet_screen(False)


if __name__ == "__main__":
    unittest.main()

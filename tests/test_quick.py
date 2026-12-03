"""ATALHOS: audio output switching, lock, suspend, reboot and power off. No test runs a real command."""
import subprocess
import unittest
from unittest import mock

import hud_quick
import hud_system
from tests.fixture_pwdump import ANALOG, HDMI, dump


def completed(stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


class AudioOutputsTest(unittest.TestCase):
    def test_parses_sinks_and_marks_the_default(self):
        outputs = hud_system.parse_outputs(dump())

        self.assertEqual([(o["name"], o["default"]) for o in outputs], [(HDMI, True), (ANALOG, False)])
        self.assertEqual(outputs[0]["id"], 52)
        self.assertIn("HDMI", outputs[0]["label"])

    def test_garbage_dump_raises(self):
        for bad in ("", "not json", '{"a": 1}'):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                hud_system.parse_outputs(bad)

    def test_listing_runs_pw_dump(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=completed(dump())) as run:
            outputs = hud_system.audio_outputs()

        self.assertEqual(run.call_args.args[0], ["pw-dump"])
        self.assertEqual(len(outputs), 2)

    def test_set_resolves_the_name_to_the_current_id(self):
        # ids change when PipeWire restarts: the name is the stable key
        runs = [completed(dump(hdmi_id=60, analog_id=61)), completed(), completed(dump(default=ANALOG))]
        with mock.patch.object(hud_system.subprocess, "run", side_effect=runs) as run:
            outputs = hud_system.set_audio_output(ANALOG)

        self.assertEqual(run.call_args_list[1].args[0], ["wpctl", "set-default", "61"])
        self.assertEqual([o["name"] for o in outputs if o["default"]], [ANALOG])

    def test_unknown_or_invalid_name_runs_nothing(self):
        for name in ("alsa_output.gone", "", None, 33, ["x"]):
            with self.subTest(name=name), \
                    mock.patch.object(hud_system.subprocess, "run", return_value=completed(dump())) as run, \
                    self.assertRaises(ValueError):
                hud_system.set_audio_output(name)
            self.assertNotIn("set-default", [arg for call in run.call_args_list for arg in call.args[0]])

    def test_failed_command_raises(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=completed(code=1, stderr="pw-dump: no core\n")), \
                self.assertRaisesRegex(RuntimeError, "no core"):
            hud_system.audio_outputs()


class QuickActionTest(unittest.TestCase):
    def test_lock_runs_now_and_reports_failure(self):
        with mock.patch.object(hud_quick.subprocess, "run", return_value=completed()) as run:
            hud_quick.quick_action("lock")
        self.assertEqual(run.call_args.args[0], ["cinnamon-screensaver-command", "--lock"])

        with mock.patch.object(hud_quick.subprocess, "run", return_value=completed(code=1, stderr="no screensaver\n")), \
                self.assertRaisesRegex(RuntimeError, "no screensaver"):
            hud_quick.quick_action("lock")

    def test_suspend_is_deferred_so_the_reply_reaches_the_tablet(self):
        with mock.patch.object(hud_quick.threading, "Timer") as timer, \
                mock.patch.object(hud_quick.subprocess, "run") as run:
            hud_quick.quick_action("suspend")

        run.assert_not_called()
        delay, fn = timer.call_args.args[:2]
        self.assertEqual(delay, hud_quick.SUSPEND_DELAY_S)
        timer.return_value.start.assert_called_once_with()
        with mock.patch.object(hud_quick.subprocess, "run", return_value=completed()) as run:
            fn(*timer.call_args.kwargs["args"])
        self.assertEqual(run.call_args.args[0], ["systemctl", "suspend"])

    def test_reboot_and_poweroff_are_deferred_too(self):
        for action, args in (("reboot", ["systemctl", "reboot"]), ("poweroff", ["systemctl", "poweroff"])):
            with self.subTest(action=action), mock.patch.object(hud_quick.threading, "Timer") as timer, \
                    mock.patch.object(hud_quick.subprocess, "run") as run:
                hud_quick.quick_action(action)

            run.assert_not_called()
            self.assertEqual(timer.call_args.args[0], hud_quick.SUSPEND_DELAY_S)
            self.assertEqual(timer.call_args.kwargs["args"], (args,))
            timer.return_value.start.assert_called_once_with()

    def test_deferred_failure_is_logged_not_raised(self):
        with mock.patch.object(hud_quick.subprocess, "run", side_effect=OSError("no systemctl")), \
                mock.patch("builtins.print") as log:
            hud_quick._run_logged(["systemctl", "suspend"])

        self.assertIn("no systemctl", log.call_args.args[0])

    def test_unknown_action_runs_nothing(self):
        with mock.patch.object(hud_quick.subprocess, "run") as run, mock.patch.object(hud_quick.threading, "Timer") as timer:
            for action in ("shutdown", "halt", "", None):
                with self.subTest(action=action), self.assertRaises(ValueError):
                    hud_quick.quick_action(action)

        run.assert_not_called()
        timer.assert_not_called()


if __name__ == "__main__":
    unittest.main()

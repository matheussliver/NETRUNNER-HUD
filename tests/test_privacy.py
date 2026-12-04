"""ATALHOS > CHAMADA: microphone mute and camera off. No test touches real devices."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import hud_privacy


def completed(stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


class MicTest(unittest.TestCase):
    def test_reads_mute_state_of_the_default_source(self):
        for out, muted in (("Volume: 0.71\n", False), ("Volume: 0.71 [MUTED]\n", True)):
            with self.subTest(out=out), mock.patch.object(hud_privacy.subprocess, "run", return_value=completed(out)) as run:
                self.assertEqual(hud_privacy.mic_muted(), muted)
            self.assertEqual(run.call_args.args[0], ["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"])

    def test_sets_mute_and_returns_the_new_state(self):
        runs = [completed(), completed("Volume: 0.71 [MUTED]\n")]
        with mock.patch.object(hud_privacy.subprocess, "run", side_effect=runs) as run:
            state = hud_privacy.set_mic(muted=True)

        self.assertEqual(run.call_args_list[0].args[0], ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"])
        self.assertTrue(state)

    def test_unmute_sends_zero(self):
        runs = [completed(), completed("Volume: 0.71\n")]
        with mock.patch.object(hud_privacy.subprocess, "run", side_effect=runs) as run:
            self.assertFalse(hud_privacy.set_mic(muted=False))
        self.assertEqual(run.call_args_list[0].args[0][-1], "0")

    def test_failure_raises(self):
        with mock.patch.object(hud_privacy.subprocess, "run", return_value=completed(code=1, stderr="no default source\n")), \
                self.assertRaisesRegex(RuntimeError, "no default source"):
            hud_privacy.mic_muted()


class CameraStateTest(unittest.TestCase):
    def setUp(self):
        self.sys = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.sys, True)
        self.state = self.sys / "netrunner-camera"
        for name, value in (("SYSFS_VIDEO", self.sys / "video4linux"), ("CAMERA_STATE", self.state)):
            patcher = mock.patch.object(hud_privacy, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_on_when_a_video_device_exists(self):
        (self.sys / "video4linux" / "video0").mkdir(parents=True)

        self.assertEqual(hud_privacy.camera_state(), "on")

    def test_off_when_the_hud_turned_it_off(self):
        self.state.write_text("/sys/devices/x/usb1/1-4\n")

        self.assertEqual(hud_privacy.camera_state(), "off")

    def test_missing_when_there_is_no_camera_at_all(self):
        self.assertEqual(hud_privacy.camera_state(), "missing")


class SetCameraTest(unittest.TestCase):
    def test_runs_the_helper_through_sudo_without_a_prompt(self):
        for on, arg in ((False, "off"), (True, "on")):
            with self.subTest(on=on), mock.patch.object(hud_privacy.subprocess, "run", return_value=completed()) as run, \
                    mock.patch.object(hud_privacy, "camera_state", return_value="on" if on else "off"):
                self.assertEqual(hud_privacy.set_camera(on=on), "on" if on else "off")
            self.assertEqual(run.call_args.args[0], ["sudo", "-n", hud_privacy.CAMERA_HELPER, arg])

    def test_missing_sudo_rule_gives_a_clear_error(self):
        with mock.patch.object(hud_privacy.subprocess, "run",
                               return_value=completed(code=1, stderr="sudo: a password is required\n")), \
                self.assertRaisesRegex(RuntimeError, "regra sudo"):
            hud_privacy.set_camera(on=False)

    def test_helper_failure_is_reported(self):
        with mock.patch.object(hud_privacy.subprocess, "run", return_value=completed(code=1, stderr="nenhuma câmera USB\n")), \
                self.assertRaisesRegex(RuntimeError, "nenhuma câmera"):
            hud_privacy.set_camera(on=False)


class ApplyTest(unittest.TestCase):
    def test_dispatches_and_reports_both_states(self):
        with mock.patch.object(hud_privacy, "set_mic") as set_mic, mock.patch.object(hud_privacy, "set_camera") as set_cam, \
                mock.patch.object(hud_privacy, "status", return_value={"mic_muted": True, "camera": "on"}):
            result = hud_privacy.apply({"device": "mic", "off": True})
            hud_privacy.apply({"device": "camera", "off": True})

        set_mic.assert_called_once_with(muted=True)
        set_cam.assert_called_once_with(on=False)
        self.assertEqual(result, {"mic_muted": True, "camera": "on"})

    def test_bad_requests_change_nothing(self):
        with mock.patch.object(hud_privacy, "set_mic") as set_mic, mock.patch.object(hud_privacy, "set_camera") as set_cam:
            for body in (None, [], {"device": "speaker", "off": True}, {"device": "mic", "off": "yes"},
                         {"device": "camera"}, {"device": "mic", "off": 1}):
                with self.subTest(body=body), self.assertRaises(ValueError):
                    hud_privacy.apply(body)

        set_mic.assert_not_called()
        set_cam.assert_not_called()

    def test_status_survives_a_mic_failure(self):
        with mock.patch.object(hud_privacy, "mic_muted", side_effect=RuntimeError("no pipewire")), \
                mock.patch.object(hud_privacy, "camera_state", return_value="on"):
            self.assertEqual(hud_privacy.status(), {"mic_muted": None, "camera": "on"})


if __name__ == "__main__":
    unittest.main()

"""SYS::MAINT and AUDIO::STREAM feeds, with apt, systemctl and D-Bus faked."""
import subprocess
import unittest
from collections import namedtuple
from unittest import mock

import dbus

import hud_system

APT_OUT = """Listing...
firefox/noble-updates 133.0 amd64 [upgradable from: 132.0]
openssl/noble-security 3.0.13-0ubuntu3.5 amd64 [upgradable from: 3.0.13-0ubuntu3.4]
WARNING: apt does not have a stable CLI interface.
"""


def completed(stdout):
    return subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")


class MaintTest(unittest.TestCase):
    def test_counts_updates_and_security_with_c_locale(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=completed(APT_OUT)) as run:
            updates = hud_system._apt_updates()

        self.assertEqual(updates, (2, 1))
        self.assertEqual(run.call_args.kwargs["env"]["LANG"], "C")

    def test_failed_units_for_system_and_user(self):
        out = "casper-md5check.service loaded failed failed Verify Live ISO checksums\n\n"
        with mock.patch.object(hud_system.subprocess, "run", return_value=completed(out)) as run:
            system = hud_system._failed_units(False)
            hud_system._failed_units(True)

        self.assertEqual(system, ["casper-md5check.service"])
        self.assertIn("--user", run.call_args.args[0])

    def test_mounts_skip_pseudo_filesystems_and_duplicates(self):
        Part = namedtuple("Part", "device mountpoint fstype")
        Usage = namedtuple("Usage", "total used free")
        parts = [Part("/dev/nvme0n1p2", "/", "ext4"), Part("/dev/nvme0n1p2", "/var/snap", "ext4"),
                 Part("/dev/loop0", "/snap/core", "squashfs"), Part("tmpfs", "/run", "tmpfs"),
                 Part("/dev/sdb1", "/media/usb", "ext4"), Part("/dev/x", "/snap/x", "ext4")]
        with mock.patch.object(hud_system.psutil, "disk_partitions", return_value=parts), \
                mock.patch.object(hud_system.shutil, "disk_usage", side_effect=[Usage(100, 77, 23), Usage(0, 0, 0)]):
            mounts = hud_system._mounts()

        self.assertEqual([m["mount"] for m in mounts], ["/", "/media/usb"])
        self.assertEqual((mounts[0]["percent"], mounts[1]["percent"]), (77.0, 0))

    def test_maint_refresh_combines_everything(self):
        with mock.patch.object(hud_system, "_apt_updates", return_value=(3, 1)), \
                mock.patch.object(hud_system, "_failed_units", side_effect=[["a.service"], ["b.service"]]), \
                mock.patch.object(hud_system, "_mounts", return_value=[]):
            result = hud_system.maint_refresh()

        self.assertEqual(result["failed_units"], ["a.service", "user:b.service"])
        self.assertEqual((result["updates"], result["security"], result["failed_count"]), (3, 1, 2))


class FakeProps:
    def __init__(self, values, position_error=False):
        self.values, self.position_error = values, position_error

    def Get(self, _iface, prop):
        if prop == "Position" and self.position_error:
            raise dbus.DBusException("no position")
        return self.values[prop]


class FakeBus:
    def __init__(self, players):
        self.players = players  # bus name -> FakeProps, or an exception to raise

    def list_names(self):
        return ["org.freedesktop.DBus", *self.players]

    def get_object(self, name, _path):
        player = self.players[name]
        if isinstance(player, Exception):
            raise player
        return player


def player(status, title="Song", position_error=False, length_us=180_000_000):
    meta = {"xesam:title": title, "xesam:artist": ["A", "B"], "xesam:album": "LP"}
    if length_us:
        meta["mpris:length"] = length_us
    return FakeProps({"PlaybackStatus": status, "Metadata": meta, "Position": 30_000_000}, position_error)


class MediaTest(unittest.TestCase):
    def setUp(self):
        for patcher in (mock.patch.object(hud_system.dbus, "Interface", side_effect=lambda obj, _iface: obj),
                        mock.patch.object(hud_system, "volume_state", return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def refresh(self, players):
        with mock.patch.object(hud_system.dbus, "SessionBus", return_value=FakeBus(players)):
            return hud_system.media_refresh()

    def test_prefers_playing_over_paused_and_skips_broken_players(self):
        result = self.refresh({
            "org.mpris.MediaPlayer2.vlc": player("Paused", "Old"),
            "org.mpris.MediaPlayer2.broken": dbus.DBusException("gone"),
            "org.mpris.MediaPlayer2.spotify": player("Playing", "Now"),
        })

        playing = result["playing"]
        self.assertEqual((playing["player"], playing["title"], playing["artist"]), ("spotify", "Now", "A, B"))
        self.assertEqual((playing["length_s"], playing["position_s"]), (180.0, 30.0))
        self.assertNotIn("bus_name", playing)

    def test_live_stream_without_length_or_position(self):
        result = self.refresh({"org.mpris.MediaPlayer2.firefox.instance1": player(
            "Playing", position_error=True, length_us=None)})

        self.assertEqual(result["playing"]["player"], "firefox")
        self.assertIsNone(result["playing"]["length_s"])
        self.assertIsNone(result["playing"]["position_s"])

    def test_nothing_playing(self):
        self.assertEqual(self.refresh({}), {"ok": True, "playing": None, "volume": None})

    def test_control_calls_method_on_active_player(self):
        spotify = player("Playing")
        spotify.Next = mock.Mock()
        with mock.patch.object(hud_system.dbus, "SessionBus",
                               return_value=FakeBus({"org.mpris.MediaPlayer2.spotify": spotify})):
            hud_system.media_control("next")

        spotify.Next.assert_called_once_with()

    def test_control_rejects_unknown_action_and_missing_player(self):
        with self.assertRaises(ValueError):
            hud_system.media_control("shutdown")
        with mock.patch.object(hud_system.dbus, "SessionBus", return_value=FakeBus({})), \
                self.assertRaisesRegex(RuntimeError, "no media player"):
            hud_system.media_control("play-pause")



def wpctl_out(text, code=0):
    return subprocess.CompletedProcess([], code, stdout=text, stderr="" if code == 0 else "wpctl: no sink\n")


class VolumeTest(unittest.TestCase):
    def test_parses_plain_muted_boosted_and_garbage(self):
        parse = hud_system.parse_volume

        self.assertEqual(parse("Volume: 0.45\n"), {"percent": 45, "muted": False})
        self.assertEqual(parse("Volume: 0.30 [MUTED]\n"), {"percent": 30, "muted": True})
        self.assertEqual(parse("Volume: 1.25\n"), {"percent": 125, "muted": False})
        self.assertIsNone(parse("Translate ID error: no default sink\n"))

    def test_state_reads_default_sink_in_c_locale(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=wpctl_out("Volume: 0.45\n")) as run:
            state = hud_system.volume_state()

        self.assertEqual(state, {"percent": 45, "muted": False})
        self.assertEqual(run.call_args.args[0], ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
        self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")

    def test_state_is_none_when_wpctl_fails_or_is_missing(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=wpctl_out("", 1)):
            self.assertIsNone(hud_system.volume_state())
        with mock.patch.object(hud_system.subprocess, "run", side_effect=FileNotFoundError("wpctl")):
            self.assertIsNone(hud_system.volume_state())
        with mock.patch.object(hud_system.subprocess, "run", side_effect=subprocess.TimeoutExpired("wpctl", 5)):
            self.assertIsNone(hud_system.volume_state())

    def test_set_uses_integer_percent_unmutes_and_returns_new_state(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=wpctl_out("Volume: 0.40\n")) as run:
            state = hud_system.volume_control("set", 40)

        argvs = [call.args[0] for call in run.call_args_list]
        self.assertEqual(argvs[:2], [["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "40%"],
                                     ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]])
        self.assertEqual(state, {"percent": 40, "muted": False})

    def test_mute_toggles(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=wpctl_out("Volume: 0.40 [MUTED]\n")) as run:
            state = hud_system.volume_control("mute")

        self.assertEqual(run.call_args_list[0].args[0], ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
        self.assertTrue(state["muted"])

    def test_rejects_bad_action_and_percent_without_running_wpctl(self):
        with mock.patch.object(hud_system.subprocess, "run") as run:
            for action, percent in (("boost", 10), ("set", 101), ("set", -1), ("set", True),
                                    ("set", 40.5), ("set", "40"), ("set", None)):
                with self.subTest(action=action, percent=percent), self.assertRaises(ValueError):
                    hud_system.volume_control(action, percent)

        run.assert_not_called()

    def test_failed_command_raises(self):
        with mock.patch.object(hud_system.subprocess, "run", return_value=wpctl_out("", 1)), \
                self.assertRaisesRegex(RuntimeError, "no sink"):
            hud_system.volume_control("mute")


class MediaVolumeTest(unittest.TestCase):
    def test_media_feed_carries_volume_with_and_without_player(self):
        with mock.patch.object(hud_system, "_active_player", return_value=None), \
                mock.patch.object(hud_system.dbus, "SessionBus"), \
                mock.patch.object(hud_system, "volume_state", return_value={"percent": 45, "muted": False}):
            idle = hud_system.media_refresh()

        self.assertEqual(idle, {"ok": True, "playing": None, "volume": {"percent": 45, "muted": False}})

    def test_volume_failure_keeps_the_player(self):
        state = {"player": "spotify", "bus_name": "org.mpris.MediaPlayer2.spotify", "status": "Playing"}
        with mock.patch.object(hud_system, "_active_player", return_value=state), \
                mock.patch.object(hud_system.dbus, "SessionBus"), \
                mock.patch.object(hud_system, "volume_state", return_value=None):
            result = hud_system.media_refresh()

        self.assertEqual(result["playing"]["player"], "spotify")
        self.assertIsNone(result["volume"])


if __name__ == "__main__":
    unittest.main()

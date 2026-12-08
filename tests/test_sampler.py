"""Laptop metrics: sensors, the process table and one full snapshot."""
import os
import subprocess
import shutil
import tempfile
import time
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

import psutil

import hud_server

Temp = namedtuple("Temp", "label current")
Fan = namedtuple("Fan", "label current")
Battery = namedtuple("Battery", "percent secsleft power_plugged")


class SensorsTest(unittest.TestCase):
    def test_temperatures_prefer_known_labels_and_fall_back_to_first(self):
        temps = {"k10temp": [Temp("Tccd1", 50.0), Temp("Tctl", 61.26)],
                 "amdgpu": [Temp("junction", 44.44)]}
        with mock.patch.object(hud_server.psutil, "sensors_temperatures", return_value=temps):
            result = hud_server._temperatures()

        self.assertEqual(result, {"cpu": 61.3, "gpu": 44.4, "ssd": None})

    def test_fan_rpm_is_first_reported_fan_or_none(self):
        with mock.patch.object(hud_server.psutil, "sensors_fans", return_value={"a": [], "b": [Fan("", 2100)]}):
            self.assertEqual(hud_server._fan_rpm(), 2100)
        with mock.patch.object(hud_server.psutil, "sensors_fans", return_value={}):
            self.assertIsNone(hud_server._fan_rpm())

    def test_battery_absent_plugged_and_unknown_plug_state(self):
        with mock.patch.object(hud_server.psutil, "sensors_battery", return_value=None):
            self.assertIsNone(hud_server._battery())
        with mock.patch.object(hud_server.psutil, "sensors_battery", return_value=Battery(80.04, 0, True)):
            self.assertEqual(hud_server._battery(), {"percent": 80.0, "plugged": True})
        with mock.patch.object(hud_server.psutil, "sensors_battery", return_value=Battery(50, 0, None)):
            self.assertIn(hud_server._battery()["plugged"], (True, False))

    def test_read_int_and_gpu_busy(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "ok").write_text("42\n")
        (tmp / "bad").write_text("n/a")

        self.assertEqual(hud_server._read_int(tmp / "ok"), 42)
        self.assertIsNone(hud_server._read_int(tmp / "bad"))
        self.assertIsNone(hud_server._read_int(tmp / "missing"))
        busy = hud_server._gpu_busy_percent()
        self.assertTrue(busy is None or 0 <= busy <= 100)


class ProcessTrackerTest(unittest.TestCase):
    def test_second_sample_reports_busy_own_process_and_fills_table(self):
        child = subprocess.Popen(["python3", "-c", "while True: pass"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        tracker = hud_server.ProcessTracker()

        tracker.top(0)
        time.sleep(0.5)
        top = tracker.top(5)

        mine = [p for p in top if p["pid"] == child.pid]
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["mine"])
        self.assertGreater(mine[0]["cpu"], 0)
        self.assertIn(child.pid, [row[0] for row in hud_server._proc_table])


class SnapshotTest(unittest.TestCase):
    def test_snapshot_has_every_panel_and_computes_rates(self):
        disk = psutil.disk_io_counters()
        net = psutil.net_io_counters()
        prev_disk = disk._replace(read_bytes=disk.read_bytes - 2000, write_bytes=disk.write_bytes - 1000)
        prev_net = net._replace(bytes_recv=net.bytes_recv - 500, bytes_sent=net.bytes_sent)
        tracker = mock.Mock(top=mock.Mock(return_value=[]))

        with mock.patch.object(hud_server.psutil, "disk_io_counters", return_value=disk), \
                mock.patch.object(hud_server.psutil, "net_io_counters", return_value=net):
            snap, new_disk, new_net = hud_server._snapshot(tracker, prev_disk, prev_net, 2.0)

        self.assertEqual((snap["disk"]["read_bps"], snap["disk"]["write_bps"]), (1000, 500))
        self.assertEqual((snap["net"]["rx_bps"], snap["net"]["tx_bps"]), (250, 0))
        self.assertEqual((new_disk, new_net), (disk, net))
        self.assertEqual(len(snap["cpu"]["cores"]), psutil.cpu_count())
        for key in ("host", "uptime_s", "load", "gpu_busy", "mem", "swap", "temps", "fan_rpm", "battery", "procs"):
            self.assertIn(key, snap)
        tracker.top.assert_called_once_with(hud_server.TOP_PROCESS_COUNT)

    def test_stats_route_merges_samples_and_feeds(self):
        handler = mock.Mock(spec=hud_server.Handler)
        handler.path = "/api/stats"
        with mock.patch.dict(hud_server._latest, {"cpu": {"total": 5}}, clear=True), \
                mock.patch.object(hud_server._integrations, "snapshot", return_value={"docker": None}), \
                mock.patch.object(hud_server.hud_theme, "current", return_value="snes"):
            hud_server.Handler.do_GET(handler)

        body = handler._send.call_args.args[1]
        self.assertEqual(body, b'{"cpu": {"total": 5}, "docker": null, "theme": "snes"}')


if __name__ == "__main__":
    unittest.main()

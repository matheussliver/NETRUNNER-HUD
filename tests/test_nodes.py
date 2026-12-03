"""NODES feed: parsing battery sysfs readings and reporting offline devices."""
import subprocess
import unittest
from unittest import mock

import hud_nodes


class ParseTest(unittest.TestCase):
    def test_normalises_microvolts_microamps_and_decidegrees(self):
        out = "capacity=81\nstatus=Charging\nvoltage_now=3912000\ncurrent_now=-1250000\ntemp=312\nuptime=3600.5\n"

        node = hud_nodes._parse(out)

        self.assertEqual(node, {"capacity": 81.0, "status": "CHARGING", "volt": 3.912,
                                "current_ma": -1250, "temp": 31.2, "uptime_s": 3600.5})

    def test_keeps_milliamps_as_they_are(self):
        self.assertEqual(hud_nodes._parse("current_now=850\n")["current_ma"], 850)

    def test_missing_values_become_none(self):
        node = hud_nodes._parse("capacity=\nstatus=\nvoltage_now=\n")

        self.assertIsNone(node["capacity"])
        self.assertIsNone(node["volt"])
        self.assertIsNone(node["current_ma"])
        self.assertEqual(node["status"], "?")


class RefreshTest(unittest.TestCase):
    def test_reports_online_and_offline_nodes(self):
        def fake_run(cmd, **_kwargs):
            host = cmd[-2]
            if host == "motoz2":
                return subprocess.CompletedProcess(cmd, 0, stdout="capacity=50\nuptime=10\n", stderr="")
            return subprocess.CompletedProcess(cmd, 255, stdout="", stderr="ssh: connect: No route to host\n")

        with mock.patch.object(hud_nodes.subprocess, "run", side_effect=fake_run):
            result = hud_nodes.nodes_refresh()

        phone, tablet = result["nodes"]
        self.assertTrue(phone["online"])
        self.assertEqual(phone["capacity"], 50.0)
        self.assertFalse(tablet["online"])
        self.assertIn("No route to host", tablet["error"])

    def test_phone_is_read_as_root_and_tablet_is_not(self):
        with mock.patch.object(hud_nodes.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, stdout="", stderr="")) as run:
            hud_nodes.nodes_refresh()

        shells = {call.args[0][-2]: call.args[0][-1] for call in run.call_args_list}
        self.assertEqual(shells, {"motoz2": "su -c sh", "tabletp550": "sh"})

    def test_timeout_marks_node_offline(self):
        with mock.patch.object(hud_nodes.subprocess, "run", side_effect=subprocess.TimeoutExpired("ssh", 12)):
            result = hud_nodes.nodes_refresh()

        self.assertTrue(all(not node["online"] for node in result["nodes"]))


if __name__ == "__main__":
    unittest.main()

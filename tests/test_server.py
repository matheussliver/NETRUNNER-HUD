"""HTTP routes of hud_server, exercised against a real server on a free port."""
import http.client
import json
import subprocess
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import hud_server

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), hud_server.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.notes = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.notes, True)
        patcher = mock.patch.object(hud_server, "SKETCH_DIR", self.notes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            res = conn.getresponse()
            return res.status, res.read(), res
        finally:
            conn.close()

    def post_json(self, path, payload, hud=True):
        headers = {"Content-Type": "application/json", **({"X-HUD": "1"} if hud else {})}
        status, body, _ = self.request("POST", path, json.dumps(payload).encode(), headers)
        return status, json.loads(body) if body.startswith(b"{") else body


class SketchRouteTest(ServerTest):
    def test_saves_png_to_notes(self):
        status, body, _ = self.request("POST", "/api/sketch", PNG, {"X-HUD": "1"})

        saved = list(self.notes.glob("rascunho-*.png"))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["bytes"], len(PNG))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_bytes(), PNG)

    def test_two_saves_in_the_same_second_keep_both(self):
        with mock.patch.object(hud_server.time, "strftime", return_value="rascunho-20261203-120000"):
            self.request("POST", "/api/sketch", PNG, {"X-HUD": "1"})
            self.request("POST", "/api/sketch", PNG + b"2", {"X-HUD": "1"})

        self.assertEqual(len(list(self.notes.glob("rascunho-*.png"))), 2)

    def test_requires_hud_header(self):
        status, _, _ = self.request("POST", "/api/sketch", PNG)

        self.assertEqual(status, 403)
        self.assertEqual(list(self.notes.iterdir()), [])

    def test_rejects_non_png(self):
        status, _, _ = self.request("POST", "/api/sketch", b"<svg/>", {"X-HUD": "1"})

        self.assertEqual(status, 400)
        self.assertEqual(list(self.notes.iterdir()), [])

    def test_rejects_empty_body(self):
        status, _, _ = self.request("POST", "/api/sketch", b"", {"X-HUD": "1"})

        self.assertEqual(status, 413)

    def test_rejects_oversized_body_without_reading_it(self):
        headers = {"X-HUD": "1", "Content-Length": str(hud_server.MAX_SKETCH_BYTES + 1)}
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/sketch")
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.endheaders()
        status = conn.getresponse().status
        conn.close()

        self.assertEqual(status, 413)

    def test_rejects_malformed_content_length(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/sketch")
        conn.putheader("X-HUD", "1")
        conn.putheader("Content-Length", "abc")
        conn.endheaders()
        status = conn.getresponse().status
        conn.close()

        self.assertEqual(status, 400)


class SketchFailureTest(ServerTest):
    def test_unwritable_notes_answers_json_error(self):
        with mock.patch.object(hud_server, "_write_new_sketch", side_effect=OSError("No space left on device")):
            status, body, _ = self.request("POST", "/api/sketch", PNG, {"X-HUD": "1"})

        self.assertEqual(status, 507)
        self.assertFalse(json.loads(body)["ok"])


class FontRouteTest(ServerTest):
    def test_serves_the_bundled_fonts(self):
        for name in ("orbitron.woff2", "share-tech-mono.woff2", "press-start-2p.woff2", "vt323.woff2",
                     "pixelify-sans.woff2"):
            with self.subTest(name=name):
                status, body, res = self.request("GET", f"/fonts/{name}")
                self.assertEqual((status, res.getheader("Content-Type"), body[:4]), (200, "font/woff2", b"wOF2"))

    def test_other_paths_under_fonts_are_not_served(self):
        for path in ("/fonts/../hud_server.py", "/fonts/x.woff2", "/fonts/"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0], 404)

    def test_page_no_longer_loads_google_fonts(self):
        _, body, _ = self.request("GET", "/")

        self.assertNotIn(b"fonts.googleapis.com", body)
        self.assertIn(b"/fonts/orbitron.woff2", body)


class GalleryRouteTest(ServerTest):
    def save(self, name, data=PNG):
        (self.notes / name).write_bytes(data)

    def test_lists_newest_first_including_same_second_saves(self):
        for name in ("rascunho-20261203-120000.png", "rascunho-20261203-120000-2.png",
                     "rascunho-20261202-090000.png", "rascunho-20261203-120000-10.png"):
            self.save(name)

        status, body, _ = self.request("GET", "/api/sketches")

        names = [item["name"] for item in json.loads(body)["sketches"]]
        self.assertEqual(status, 200)
        self.assertEqual(names, ["rascunho-20261203-120000-10.png", "rascunho-20261203-120000-2.png",
                                 "rascunho-20261203-120000.png", "rascunho-20261202-090000.png"])

    def test_listing_ignores_other_files_and_reports_size(self):
        self.save("rascunho-20261203-120000.png")
        self.save("notas.txt", b"x")
        self.save("rascunho-x.png")
        (self.notes / "rascunho-20261203-130000.png").mkdir()

        sketches = json.loads(self.request("GET", "/api/sketches")[1])["sketches"]

        self.assertEqual([(s["name"], s["bytes"]) for s in sketches], [("rascunho-20261203-120000.png", len(PNG))])
        self.assertIn("mtime", sketches[0])

    def test_listing_is_capped(self):
        for i in range(hud_server.GALLERY_LIMIT + 5):
            self.save(f"rascunho-20261203-1{i:05d}.png")

        sketches = json.loads(self.request("GET", "/api/sketches")[1])["sketches"]

        self.assertEqual(len(sketches), hud_server.GALLERY_LIMIT)
        self.assertEqual(sketches[0]["name"], f"rascunho-20261203-1{hud_server.GALLERY_LIMIT + 4:05d}.png")

    def test_empty_or_missing_folder_lists_nothing(self):
        self.notes.rmdir()

        status, body, _ = self.request("GET", "/api/sketches")

        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "sketches": []}))

    def test_serves_exact_png_bytes(self):
        data = PNG + b"drawing"
        self.save("rascunho-20261203-120000-2.png", data)

        status, body, res = self.request("GET", "/api/sketch/rascunho-20261203-120000-2.png")

        self.assertEqual((status, body, res.getheader("Content-Type")), (200, data, "image/png"))

    def test_rejects_names_outside_the_pattern(self):
        for name in ("..%2Fhud_server.py", "%2e%2e%2fhud_server.py", "rascunho-x.png",
                     "rascunho-20261203-120000.png%00.txt", "notas.txt", ""):
            with self.subTest(name=name):
                self.assertEqual(self.request("GET", f"/api/sketch/{name}")[0], 400)
        self.assertEqual(self.request("GET", "/api/sketch/../hud_server.py")[0], 400)

    def test_missing_sketch_is_404(self):
        self.assertEqual(self.request("GET", "/api/sketch/rascunho-20261203-120000.png")[0], 404)


class KillRouteTest(ServerTest):
    def test_kills_own_process(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(child.wait)

        status, body = self.post_json("/api/proc/kill", {"pid": child.pid, "name": "sleep"})

        self.assertEqual(status, 200)
        self.assertEqual(body["alive"], False)

    def test_refusal_is_409(self):
        status, body = self.post_json("/api/proc/kill", {"pid": 1, "name": "systemd"})

        self.assertEqual(status, 409)
        self.assertFalse(body["ok"])

    def test_bad_body_is_400(self):
        status, _ = self.post_json("/api/proc/kill", {"pid": "abc"})

        self.assertEqual(status, 400)

    def test_requires_hud_header(self):
        child = subprocess.Popen(["sleep", "60"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)

        status, _ = self.post_json("/api/proc/kill", {"pid": child.pid, "name": "sleep"}, hud=False)

        self.assertEqual(status, 403)
        self.assertIsNone(child.poll())


class VolumeRouteTest(ServerTest):
    def test_set_returns_new_state(self):
        with mock.patch.object(hud_server, "volume_control", return_value={"percent": 40, "muted": False}) as control:
            status, body = self.post_json("/api/volume", {"action": "set", "percent": 40})

        self.assertEqual((status, body), (200, {"ok": True, "volume": {"percent": 40, "muted": False}}))
        control.assert_called_once_with("set", 40)

    def test_mute_needs_no_percent(self):
        with mock.patch.object(hud_server, "volume_control", return_value={"percent": 40, "muted": True}) as control:
            status, _ = self.post_json("/api/volume", {"action": "mute"})

        self.assertEqual(status, 200)
        control.assert_called_once_with("mute", None)

    def test_requires_hud_header(self):
        with mock.patch.object(hud_server, "volume_control") as control:
            status, _ = self.post_json("/api/volume", {"action": "mute"}, hud=False)

        self.assertEqual(status, 403)
        control.assert_not_called()

    def test_invalid_request_is_400(self):
        with mock.patch.object(hud_server, "volume_control", side_effect=ValueError("bad percent")):
            status, body = self.post_json("/api/volume", {"action": "set", "percent": 500})
        malformed, _, _ = self.request("POST", "/api/volume", b"{not json", {"X-HUD": "1"})

        self.assertEqual((status, body["ok"], malformed), (400, False, 400))

    def test_wpctl_failure_is_409(self):
        with mock.patch.object(hud_server, "volume_control", side_effect=RuntimeError("no sink")):
            status, body = self.post_json("/api/volume", {"action": "mute"})

        self.assertEqual(status, 409)
        self.assertIn("no sink", body["error"])


class AttentionRouteTest(ServerTest):
    def test_dismiss_passes_items_on(self):
        items = [{"id": "agy:c1", "at": 1796316216.3982093}]
        with mock.patch.object(hud_server, "dismiss_items") as dismiss:
            status, body = self.post_json("/api/attention/dismiss", {"items": items})

        self.assertEqual((status, body), (200, {"ok": True}))
        dismiss.assert_called_once_with(items)

    def test_needs_hud_header_and_valid_items(self):
        with mock.patch.object(hud_server, "dismiss_items") as dismiss:
            forbidden, _ = self.post_json("/api/attention/dismiss", {"items": []}, hud=False)
        dismiss.assert_not_called()
        bad, body = self.post_json("/api/attention/dismiss", {"items": "all"})
        malformed, _, _ = self.request("POST", "/api/attention/dismiss", b"{x", {"X-HUD": "1"})

        self.assertEqual((forbidden, bad, body["ok"], malformed), (403, 400, False, 400))


class HostGuardTest(ServerTest):
    def test_rebound_domain_is_refused_for_reads_and_writes(self):
        evil = {"Host": f"evil.example:{self.port}"}
        with mock.patch.object(hud_server, "kill_process") as kill:
            get, _, _ = self.request("GET", "/api/stats", headers=evil)
            post, _, _ = self.request("POST", "/api/proc/kill", b'{"pid": 1, "name": "x"}',
                                      {**evil, "X-HUD": "1", "Content-Type": "application/json"})

        self.assertEqual((get, post), (403, 403))
        kill.assert_not_called()

    def test_foreign_origin_is_refused_even_with_a_local_host(self):
        headers = {"Host": f"localhost:{self.port}", "Origin": "http://evil.example", "X-HUD": "1",
                   "Content-Type": "application/json"}
        with mock.patch.object(hud_server, "volume_control") as control:
            status, _, _ = self.request("POST", "/api/volume", b'{"action": "mute"}', headers)

        self.assertEqual(status, 403)
        control.assert_not_called()

    def test_localhost_names_and_same_origin_pass(self):
        for host in (f"localhost:{self.port}", f"127.0.0.1:{self.port}", f"LOCALHOST:{self.port}"):
            with self.subTest(host=host), \
                    mock.patch.object(hud_server, "volume_control", return_value={"percent": 1, "muted": False}):
                status, _, _ = self.request("POST", "/api/volume", b'{"action": "mute"}',
                                            {"Host": host, "Origin": f"http://{host}", "X-HUD": "1"})
                self.assertEqual(status, 200)

    def test_missing_host_or_other_port_is_refused(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest("GET", "/api/stats", skip_host=True)
            conn.endheaders()
            no_host = conn.getresponse().status
        finally:
            conn.close()
        other, _, _ = self.request("GET", "/api/stats", headers={"Host": "localhost:1"})

        self.assertEqual((no_host, other), (403, 403))

    def test_responses_carry_security_headers(self):
        _, _, res = self.request("GET", "/api/sketches")

        self.assertEqual(res.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.getheader("X-Frame-Options"), "DENY")

    def test_negative_content_length_does_not_read_to_eof(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/volume")
            conn.putheader("X-HUD", "1")
            conn.putheader("Content-Length", "-1")
            conn.endheaders()
            status = conn.getresponse().status  # would hang until the 5 s timeout if the server read to EOF
        finally:
            conn.close()

        self.assertEqual(status, 400)


class QuickRoutesTest(ServerTest):
    def test_outputs_listing_needs_no_header(self):
        with mock.patch.object(hud_server, "audio_outputs", return_value=[{"name": "a", "default": True}]):
            status, body, _ = self.request("GET", "/api/audio/outputs")

        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "outputs": [{"name": "a", "default": True}]}))

    def test_outputs_listing_failure_is_409(self):
        with mock.patch.object(hud_server, "audio_outputs", side_effect=RuntimeError("no core")):
            status, body, _ = self.request("GET", "/api/audio/outputs")

        self.assertEqual(status, 409)

    def test_set_output_by_name(self):
        with mock.patch.object(hud_server, "set_audio_output", return_value=[]) as set_output:
            status, body = self.post_json("/api/audio/output", {"name": "alsa_output.x"})

        self.assertEqual((status, body), (200, {"ok": True, "outputs": []}))
        set_output.assert_called_once_with("alsa_output.x")

    def test_set_output_errors(self):
        with mock.patch.object(hud_server, "set_audio_output", side_effect=ValueError("unknown output")):
            unknown, _ = self.post_json("/api/audio/output", {"name": "nope"})
        with mock.patch.object(hud_server, "set_audio_output") as set_output:
            no_header, _ = self.post_json("/api/audio/output", {"name": "x"}, hud=False)

        self.assertEqual((unknown, no_header), (400, 403))
        set_output.assert_not_called()

    def test_quick_actions(self):
        with mock.patch.object(hud_server, "quick_action") as action:
            ok, _ = self.post_json("/api/quick/lock", {})
            no_header, _ = self.post_json("/api/quick/suspend", {}, hud=False)
        with mock.patch.object(hud_server, "quick_action", side_effect=ValueError("unknown")):
            unknown, _ = self.post_json("/api/quick/reboot", {})
        with mock.patch.object(hud_server, "quick_action", side_effect=RuntimeError("no screensaver")):
            failed, body = self.post_json("/api/quick/lock", {})

        self.assertEqual((ok, no_header, unknown, failed), (200, 403, 400, 409))
        action.assert_called_once_with("lock")
        self.assertIn("no screensaver", body["error"])


class LauncherRoutesTest(ServerTest):
    def setUp(self):
        super().setUp()
        self.launcher = mock.Mock()
        patcher = mock.patch.object(hud_server, "_launcher", self.launcher)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_catalog_needs_no_header(self):
        self.launcher.catalog.return_value = {"apps": [{"id": "firefox", "name": "Firefox"}], "projects": []}

        status, body, _ = self.request("GET", "/api/launcher")

        self.assertEqual((status, json.loads(body)),
                         (200, {"ok": True, "apps": [{"id": "firefox", "name": "Firefox"}], "projects": []}))

    def test_launch_passes_kind_and_id_and_needs_the_header(self):
        self.launcher.launch.return_value = {"launched": "Terminal"}

        ok, body = self.post_json("/api/launch", {"kind": "app", "id": "org.gnome.Terminal"})
        no_header, _ = self.post_json("/api/launch", {"kind": "app", "id": "firefox"}, hud=False)

        self.assertEqual((ok, body, no_header), (200, {"ok": True, "launched": "Terminal"}, 403))
        self.launcher.launch.assert_called_once_with("app", "org.gnome.Terminal")

    def test_launch_errors(self):
        self.launcher.launch.side_effect = ValueError("app fora da lista")
        unlisted, _ = self.post_json("/api/launch", {"kind": "app", "id": "rm"})
        not_a_dict, _ = self.post_json("/api/launch", ["app", "x"])
        self.launcher.launch.side_effect = RuntimeError("gtk-launch falhou")
        failed, body = self.post_json("/api/launch", {"kind": "app", "id": "firefox"})

        self.assertEqual((unlisted, not_a_dict, failed), (400, 400, 409))
        self.assertIn("gtk-launch", body["error"])

    def test_icon_is_served_with_a_strict_policy(self):
        self.launcher.icon.return_value = (b"<svg/>", "image/svg+xml")

        status, body, res = self.request("GET", "/api/launcher/icon/firefox")

        self.assertEqual((status, body, res.getheader("Content-Type")), (200, b"<svg/>", "image/svg+xml"))
        self.assertIn("default-src 'none'", res.getheader("Content-Security-Policy"))
        self.launcher.icon.assert_called_once_with("firefox")

    def test_unlisted_or_missing_icon_is_404(self):
        for error in (ValueError("fora"), LookupError("sem")):
            self.launcher.icon.side_effect = error
            with self.subTest(error=error):
                status, _, _ = self.request("GET", "/api/launcher/icon/whatever")
                self.assertEqual(status, 404)


class PrivacyRoutesTest(ServerTest):
    def test_status_needs_no_header(self):
        with mock.patch.object(hud_server, "privacy_status", return_value={"mic_muted": False, "camera": "on"}):
            status, body, _ = self.request("GET", "/api/privacy")

        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "mic_muted": False, "camera": "on"}))

    def test_toggle_passes_the_body_and_needs_the_header(self):
        with mock.patch.object(hud_server, "privacy_apply", return_value={"mic_muted": True, "camera": "on"}) as apply:
            ok, body = self.post_json("/api/privacy", {"device": "mic", "off": True})
            no_header, _ = self.post_json("/api/privacy", {"device": "camera", "off": True}, hud=False)

        self.assertEqual((ok, body, no_header), (200, {"ok": True, "mic_muted": True, "camera": "on"}, 403))
        apply.assert_called_once_with({"device": "mic", "off": True})

    def test_toggle_errors(self):
        with mock.patch.object(hud_server, "privacy_apply", side_effect=ValueError("bad request")):
            bad, _ = self.post_json("/api/privacy", {"device": "speaker"})
        with mock.patch.object(hud_server, "privacy_apply", side_effect=RuntimeError("falta a regra sudo da câmera")):
            failed, body = self.post_json("/api/privacy", {"device": "camera", "off": True})

        self.assertEqual((bad, failed), (400, 409))
        self.assertIn("regra sudo", body["error"])


class ThemeRoutesTest(ServerTest):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(hud_server.hud_theme, "CONFIG_PATH", self.notes / "theme.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reads_and_saves_the_theme(self):
        _, before, _ = self.request("GET", "/api/theme")
        saved, body = self.post_json("/api/theme", {"theme": "snes"})
        _, after, _ = self.request("GET", "/api/theme")

        self.assertEqual(json.loads(before), {"ok": True, "theme": "cyberpunk", "themes": ["cyberpunk", "gameboy", "snes"]})
        self.assertEqual((saved, body), (200, {"ok": True, "theme": "snes"}))
        self.assertEqual(json.loads(after)["theme"], "snes")

    def test_saving_needs_the_header_and_a_known_theme(self):
        no_header, _ = self.post_json("/api/theme", {"theme": "gameboy"}, hud=False)
        unknown, _ = self.post_json("/api/theme", {"theme": "vaporwave"})

        self.assertEqual((no_header, unknown), (403, 400))
        self.assertEqual(json.loads(self.request("GET", "/api/theme")[1])["theme"], "cyberpunk")

    def test_stats_carry_the_theme_so_every_screen_follows(self):
        self.post_json("/api/theme", {"theme": "gameboy"})

        _, body, _ = self.request("GET", "/api/stats")

        self.assertEqual(json.loads(body)["theme"], "gameboy")


class OtherRoutesTest(ServerTest):
    def test_media_requires_known_action_and_header(self):
        with mock.patch.object(hud_server, "media_control") as control:
            unknown, _ = self.post_json("/api/media/shutdown", {})
            no_header, _ = self.post_json("/api/media/next", {}, hud=False)
            ok, _ = self.post_json("/api/media/next", {})

        self.assertEqual((unknown, no_header, ok), (403, 403, 200))
        control.assert_called_once_with("next")

    def test_media_player_error_is_409(self):
        with mock.patch.object(hud_server, "media_control", side_effect=RuntimeError("no player")):
            status, body = self.post_json("/api/media/play-pause", {})

        self.assertEqual(status, 409)
        self.assertIn("no player", body["error"])

    def test_cross_origin_preflight_is_not_allowed(self):
        status, _, res = self.request("OPTIONS", "/api/proc/kill", headers={
            "Origin": "http://evil.example", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-hud"})

        self.assertGreaterEqual(status, 400)
        self.assertIsNone(res.getheader("Access-Control-Allow-Origin"))

    def test_procs_lists_table_sorted_by_memory(self):
        table = [(1, 9.0, 10), (2, 1.0, 30)]
        with mock.patch.object(hud_server, "_proc_table", table), \
                mock.patch.object(hud_server, "describe_processes", side_effect=lambda rows: [r[0] for r in rows]):
            _, by_cpu, _ = self.request("GET", "/api/procs")
            _, by_mem, _ = self.request("GET", "/api/procs?sort=mem")

        self.assertEqual(json.loads(by_cpu), {"procs": [1, 2], "total": 2})
        self.assertEqual(json.loads(by_mem)["procs"], [2, 1])

    def test_serves_page_and_404(self):
        page, body, _ = self.request("GET", "/")
        missing, _, _ = self.request("GET", "/../hud_server.py")

        self.assertEqual(page, 200)
        self.assertIn(b"NETRUNNER", body)
        self.assertEqual(missing, 404)


if __name__ == "__main__":
    unittest.main()

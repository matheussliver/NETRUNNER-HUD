"""ATALHOS > APPS and PROJETOS: what the tablet may open on the laptop. No test starts a real program."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import hud_launcher

INSTALLED = {"org.gnome.Terminal": "Terminal", "firefox": "Firefox Web Browser", "code": "Visual Studio Code"}


class LauncherCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = self.tmp / "launcher.json"
        self.root = self.tmp / "projetos"
        self.root.mkdir()

    def project(self, name, age_s=0):
        path = self.root / name
        path.mkdir()
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
        return path

    def write_config(self, **config):
        self.config.write_text(json.dumps(config))

    def launcher(self, icons=None):
        icons = icons or {}
        return hud_launcher.Launcher(self.config, resolve_app=INSTALLED.get, find_icon=icons.get)


class CatalogTest(LauncherCase):
    def test_lists_only_installed_apps_in_config_order(self):
        self.write_config(apps=["firefox", "not.installed", "org.gnome.Terminal"])

        apps = self.launcher().catalog()["apps"]

        self.assertEqual(apps, [{"id": "firefox", "name": "Firefox Web Browser"},
                                {"id": "org.gnome.Terminal", "name": "Terminal"}])

    def test_without_config_uses_the_defaults_that_are_installed(self):
        catalog = self.launcher().catalog()

        self.assertEqual([a["id"] for a in catalog["apps"]],
                         [a for a in hud_launcher.DEFAULT_APPS if a in INSTALLED])
        self.assertEqual(catalog["projects"], [])

    def test_projects_are_the_newest_folders_of_each_root(self):
        self.project("velho", age_s=900)
        self.project("novo", age_s=10)
        self.project(".oculto")
        (self.root / "arquivo.zip").write_text("x")
        self.write_config(project_roots=[str(self.root)], projects_max=5)

        projects = self.launcher().catalog()["projects"]

        self.assertEqual([p["name"] for p in projects], ["novo", "velho"])
        self.assertEqual(projects[0]["root"], "projetos")
        self.assertNotIn("path", projects[0])  # the tablet never sees or sends paths

    def test_projects_max_caps_the_list(self):
        for i in range(5):
            self.project(f"p{i}", age_s=i)
        self.write_config(project_roots=[str(self.root)], projects_max=3)

        self.assertEqual([p["name"] for p in self.launcher().catalog()["projects"]], ["p0", "p1", "p2"])

    def test_tilde_root_and_missing_root(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp)}):
            self.project("site")
            self.write_config(project_roots=["~/projetos", "~/nao-existe"])
            names = [p["name"] for p in self.launcher().catalog()["projects"]]

        self.assertEqual(names, ["site"])

    def test_broken_config_falls_back_to_defaults(self):
        for raw in ("{not json", '["a list"]', json.dumps({"apps": "firefox", "project_roots": 3,
                                                           "projects_max": "x", "terminal": ["no-dir"]})):
            with self.subTest(raw=raw):
                self.config.write_text(raw)
                config = hud_launcher.load_config(self.config)
                self.assertEqual(config, hud_launcher.DEFAULTS)

    def test_bad_app_ids_are_dropped(self):
        self.write_config(apps=["firefox", "../../etc/passwd", "a b", 7, "org.gnome.Terminal"])

        self.assertEqual(hud_launcher.load_config(self.config)["apps"], ["firefox", "org.gnome.Terminal"])


class LaunchTest(LauncherCase):
    def setUp(self):
        super().setUp()
        self.site = self.project("site")
        self.write_config(apps=["org.gnome.Terminal", "firefox"], project_roots=[str(self.root)])
        patcher = mock.patch.object(hud_launcher, "_spawn")
        self.spawn = patcher.start()
        self.addCleanup(patcher.stop)

    def test_app_runs_gtk_launch_with_its_id(self):
        result = self.launcher().launch("app", "firefox")

        self.spawn.assert_called_once_with(["gtk-launch", "firefox"])
        self.assertEqual(result, {"launched": "Firefox Web Browser"})

    def test_project_opens_in_the_editor_or_a_terminal_there(self):
        launcher = self.launcher()
        pid = launcher.catalog()["projects"][0]["id"]

        launcher.launch("editor", pid)
        launcher.launch("terminal", pid)

        self.assertEqual(self.spawn.call_args_list[0].args[0], ["code", str(self.site)])
        self.assertEqual(self.spawn.call_args_list[1].args[0], ["gnome-terminal", f"--working-directory={self.site}"])

    def test_custom_commands_fill_in_the_folder(self):
        self.write_config(project_roots=[str(self.root)], editor=["subl", "-n", "{dir}"], terminal=["kitty", "-d", "{dir}"])
        launcher = self.launcher()
        pid = launcher.catalog()["projects"][0]["id"]

        launcher.launch("editor", pid)

        self.spawn.assert_called_once_with(["subl", "-n", str(self.site)])

    def test_anything_not_listed_runs_nothing(self):
        launcher = self.launcher()
        cases = [("app", "code"),  # installed but not in the config
                 ("app", "../firefox"), ("editor", "0:../../etc"), ("editor", "0:nao-existe"),
                 ("terminal", "9:site"), ("terminal", str(self.site)), ("shell", "firefox"),
                 (None, None), ("app", 3)]
        for kind, item in cases:
            with self.subTest(kind=kind, item=item), self.assertRaises(ValueError):
                launcher.launch(kind, item)

        self.spawn.assert_not_called()

    def test_a_symlink_out_of_the_root_is_not_a_project(self):
        outside = self.tmp / "fora"
        outside.mkdir()
        (self.root / "atalho").symlink_to(outside)

        names = [p["name"] for p in self.launcher().catalog()["projects"]]

        self.assertEqual(names, ["site"])


class IconTest(LauncherCase):
    def test_serves_the_icon_of_a_listed_app(self):
        icon = self.tmp / "terminal.png"
        icon.write_bytes(b"\x89PNG fake")
        self.write_config(apps=["org.gnome.Terminal"])

        data, ctype = self.launcher(icons={"org.gnome.Terminal": str(icon)}).icon("org.gnome.Terminal")

        self.assertEqual((data, ctype), (b"\x89PNG fake", "image/png"))

    def test_svg_icons_keep_their_type(self):
        icon = self.tmp / "ff.svg"
        icon.write_text("<svg/>")
        self.write_config(apps=["firefox"])

        self.assertEqual(self.launcher(icons={"firefox": str(icon)}).icon("firefox")[1], "image/svg+xml")

    def test_unlisted_app_or_missing_icon_raises(self):
        self.write_config(apps=["firefox"])
        launcher = self.launcher(icons={"code": "/usr/share/x.png"})

        with self.assertRaises(ValueError):
            launcher.icon("code")
        with self.assertRaises(LookupError):
            launcher.icon("firefox")


class SpawnTest(unittest.TestCase):
    def test_runs_in_its_own_scope_so_restarting_the_hud_keeps_the_app(self):
        proc = mock.Mock()
        proc.wait.side_effect = subprocess.TimeoutExpired("x", 1)
        with mock.patch.object(hud_launcher.subprocess, "Popen", return_value=proc) as popen:
            hud_launcher._spawn(["gtk-launch", "firefox"])

        args = popen.call_args.args[0]
        self.assertEqual(args[:3], ["systemd-run", "--user", "--scope"])
        self.assertEqual(args[-2:], ["gtk-launch", "firefox"])

    def test_quick_failure_is_reported(self):
        proc = mock.Mock(returncode=1)
        proc.wait.return_value = 1
        with mock.patch.object(hud_launcher.subprocess, "Popen", return_value=proc), \
                self.assertRaisesRegex(RuntimeError, "gtk-launch"):
            hud_launcher._spawn(["gtk-launch", "firefox"])

    def test_quick_success_is_fine(self):
        proc = mock.Mock(returncode=0)
        proc.wait.return_value = 0
        with mock.patch.object(hud_launcher.subprocess, "Popen", return_value=proc):
            hud_launcher._spawn(["gtk-launch", "firefox"])


if __name__ == "__main__":
    unittest.main()

"""ATALHOS > APPS and PROJETOS: open apps and project folders on the laptop from the tablet.

The tablet only ever sends an id from the current catalog, never a command or a path:
apps come from the config's list of desktop ids, projects are the newest folders of the
configured roots. The config is read on every call, so edits apply without a restart.

~/.config/netrunner-hud/launcher.json (every key optional):
  {"apps": ["org.gnome.Terminal", "code", "firefox"],
   "project_roots": ["~/projetos"], "projects_max": 8,
   "editor": ["code", "{dir}"], "terminal": ["gnome-terminal", "--working-directory={dir}"]}
"""
import json
import mimetypes
import re
import subprocess
import threading
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "netrunner-hud" / "launcher.json"
DEFAULT_APPS = ("org.gnome.Terminal", "code", "com.microsoft.VSCode", "firefox", "nemo", "steam")
DEFAULTS = {
    "apps": list(DEFAULT_APPS),
    "project_roots": [],
    "projects_max": 8,
    "editor": ["code", "{dir}"],
    "terminal": ["gnome-terminal", "--working-directory={dir}"],
}
APP_ID = re.compile(r"^[A-Za-z0-9][\w.-]{0,99}$")  # a desktop file id, without ".desktop"
MAX_APPS = 24
MAX_ROOTS = 8
PROJECTS_LIMIT = 12
MAX_CMD_ARGS = 12
LAUNCH_CHECK_S = 1.5  # a launch that fails at once is reported; later failures are not seen
ICON_SIZE = 96
PROJECT_KINDS = ("editor", "terminal")


def _valid_cmd(value):
    return (isinstance(value, list) and 0 < len(value) <= MAX_CMD_ARGS
            and all(isinstance(a, str) and a for a in value) and any("{dir}" in a for a in value))


def load_config(path=CONFIG_PATH):
    """The config with every missing or invalid field replaced by its default."""
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    config = {key: (list(value) if isinstance(value, list) else value) for key, value in DEFAULTS.items()}
    if isinstance(raw.get("apps"), list):
        config["apps"] = [a for a in raw["apps"] if isinstance(a, str) and APP_ID.match(a)][:MAX_APPS]
    if isinstance(raw.get("project_roots"), list):
        config["project_roots"] = [r for r in raw["project_roots"] if isinstance(r, str) and r][:MAX_ROOTS]
    limit = raw.get("projects_max")
    if isinstance(limit, int) and not isinstance(limit, bool) and 1 <= limit <= PROJECTS_LIMIT:
        config["projects_max"] = limit
    for key in PROJECT_KINDS:
        if _valid_cmd(raw.get(key)):
            config[key] = list(raw[key])
    return config


def _project_dirs(roots, limit):
    """[(id, name, root label, path)] of the newest folders directly inside the roots."""
    found = []
    for index, root in enumerate(roots):
        base = Path(root).expanduser()
        try:
            real_base = base.resolve(strict=True)
            entries = list(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.name.startswith(".") or not entry.is_dir() or entry.resolve().parent != real_base:
                    continue  # hidden, a file, or a symlink that leaves the root
                found.append((entry.stat().st_mtime, f"{index}:{entry.name}", entry.name, base.name, entry))
            except OSError:
                continue
    found.sort(key=lambda item: item[0], reverse=True)
    return [item[1:] for item in found[:limit]]


def _spawn(cmd):
    """Start cmd in its own systemd scope, so restarting the HUD does not close what it opened."""
    proc = subprocess.Popen(["systemd-run", "--user", "--scope", "--quiet", "--collect", *cmd],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    try:
        code = proc.wait(timeout=LAUNCH_CHECK_S)
    except subprocess.TimeoutExpired:
        return  # still running: the app is up
    if code != 0:
        raise RuntimeError(f"{cmd[0]} falhou (código {code})")


_gi_lock = threading.Lock()


def _desktop_info(app_id):
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except (ImportError, ValueError):
        return None
    try:
        return Gio.DesktopAppInfo.new(f"{app_id}.desktop")
    except TypeError:  # PyGObject raises this when the desktop file does not exist
        return None


def resolve_app(app_id):
    """The app's display name, or None when no such desktop file is installed."""
    with _gi_lock:
        info = _desktop_info(app_id)
        return info.get_name() if info else None


ICON_THEME_SCHEMAS = ("org.cinnamon.desktop.interface", "org.gnome.desktop.interface")


def _desktop_icon_theme_name(Gio):
    source = Gio.SettingsSchemaSource.get_default()
    for schema in ICON_THEME_SCHEMAS:
        if source is not None and source.lookup(schema, True):
            name = Gio.Settings.new(schema).get_string("icon-theme")
            if name:
                return name
    return None


def _icon_theme():
    """A GTK icon theme that needs no display: the service starts at boot, before X is up,
    and Gtk.IconTheme.get_default() then has no screen and finds nothing."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gio, Gtk
    theme = Gtk.IconTheme.new()
    name = _desktop_icon_theme_name(Gio)
    if name:
        theme.set_custom_theme(name)
    return theme


def find_icon(app_id):
    """Path of the app's icon in the desktop's icon theme, or None."""
    with _gi_lock:  # GTK is not thread-safe; the HTTP server is
        info = _desktop_info(app_id)
        icon = info.get_icon() if info else None
        if icon is None:
            return None
        try:
            found = _icon_theme().lookup_by_gicon(icon, ICON_SIZE, 0)
        except (ImportError, ValueError, AttributeError):
            return None
        return found.get_filename() if found else None


class Launcher:
    def __init__(self, config_path=CONFIG_PATH, resolve_app=resolve_app, find_icon=find_icon):
        self._config_path = config_path
        self._resolve_app = resolve_app
        self._find_icon = find_icon

    def _apps(self, config):
        names = ((app_id, self._resolve_app(app_id)) for app_id in config["apps"])
        return [{"id": app_id, "name": name} for app_id, name in names if name]

    def catalog(self):
        config = load_config(self._config_path)
        projects = _project_dirs(config["project_roots"], config["projects_max"])
        return {"apps": self._apps(config),
                "projects": [{"id": pid, "name": name, "root": root} for pid, name, root, _ in projects]}

    def launch(self, kind, item_id):
        """Open a listed app ("app") or project ("editor"/"terminal"); ValueError for anything else."""
        if not isinstance(item_id, str):
            raise ValueError("item inválido")
        config = load_config(self._config_path)
        if kind == "app":
            app = next((a for a in self._apps(config) if a["id"] == item_id), None)
            if app is None:
                raise ValueError(f"app fora da lista: {item_id[:40]}")
            _spawn(["gtk-launch", app["id"]])
            return {"launched": app["name"]}
        if kind in PROJECT_KINDS:
            match = next((p for p in _project_dirs(config["project_roots"], config["projects_max"])
                          if p[0] == item_id), None)
            if match is None:
                raise ValueError(f"projeto fora da lista: {item_id[:40]}")
            _spawn([arg.replace("{dir}", str(match[3])) for arg in config[kind]])
            return {"launched": match[1]}
        raise ValueError(f"tipo inválido: {str(kind)[:20]}")

    def icon(self, app_id):
        """(bytes, content type) of a listed app's icon; ValueError if unlisted, LookupError if none."""
        config = load_config(self._config_path)
        if app_id not in config["apps"]:
            raise ValueError("app fora da lista")
        path = self._find_icon(app_id)
        if not path:
            raise LookupError("sem ícone")
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if not ctype.startswith("image/"):
            raise LookupError("ícone não é imagem")
        return Path(path).read_bytes(), ctype

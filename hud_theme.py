"""ATALHOS > TEMA: the HUD's look. Saved on the laptop, so every screen showing the HUD
(tablet, phone, PC browser) follows the same choice. The page draws the themes itself
(html[data-theme] in index.html); this only stores which one is on.

~/.config/netrunner-hud/theme.json: {"theme": "gameboy"}
"""
import json
import os
import tempfile
from pathlib import Path

CONFIG_PATH = Path.home() / ".config" / "netrunner-hud" / "theme.json"
THEMES = ("cyberpunk", "gameboy", "snes")
DEFAULT = THEMES[0]


def current(path=CONFIG_PATH):
    """The saved theme, or the default when the file is missing, broken or names no theme."""
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return DEFAULT
    name = raw.get("theme") if isinstance(raw, dict) else None
    return name if name in THEMES else DEFAULT


def choose(body, path=CONFIG_PATH):
    """Save {"theme": name}; ValueError for anything that is not a known theme."""
    name = body.get("theme") if isinstance(body, dict) else None
    if not isinstance(name, str) or name not in THEMES:
        raise ValueError("tema desconhecido")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".theme-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump({"theme": name}, f)
        os.replace(tmp, path)  # a crash mid-write leaves the old file, never half a file
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return {"theme": name}

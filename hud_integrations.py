"""Slow-moving HUD feeds: Docker, GitHub, Claude Code, Antigravity, media, maintenance, nodes.

Each feed refreshes on its own interval in a background thread and never raises;
a failed refresh is reported as {"ok": False, "error": "..."} for that feed.
"""
import json
import subprocess
import threading
import time
from pathlib import Path

import hud_privacy
import hud_screen
from hud_antigravity import AntigravityFeed
from hud_attention import AttentionFeed
from hud_claude import ClaudeFeed
from hud_nodes import nodes_refresh
from hud_system import maint_refresh, media_refresh

DOCKER_SOCKETS = {
    "engine": "/var/run/docker.sock",
    "desktop": str(Path.home() / ".docker" / "desktop" / "docker.sock"),
}
DOCKER_EVERY_S = 10
GITHUB_EVERY_S = 120
CLAUDE_EVERY_S = 15
ANTIGRAVITY_EVERY_S = 15
MEDIA_EVERY_S = 2
MAINT_EVERY_S = 600
NODES_EVERY_S = 15
ATTENTION_EVERY_S = 1
PRIVACY_EVERY_S = 2
MAX_CONTAINERS = 10
MAX_PRS = 4
CMD_TIMEOUT_S = 20

GITHUB_QUERY = """
query {
  viewer {
    login
    pullRequests(states: OPEN, first: %d, orderBy: {field: UPDATED_AT, direction: DESC}) {
      totalCount
      nodes {
        number title
        repository { name }
        commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
      }
    }
  }
  reviews: search(query: "is:open is:pr review-requested:@me archived:false", type: ISSUE) { issueCount }
}
""" % MAX_PRS


def _run(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=CMD_TIMEOUT_S)
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "command failed").strip().splitlines()
        raise RuntimeError(lines[-1][:120] if lines else "command failed")
    return result.stdout


def docker_refresh():
    containers = []
    reachable = []
    for source, socket_path in DOCKER_SOCKETS.items():
        if not Path(socket_path).exists():
            continue
        try:
            out = _run(["docker", "-H", f"unix://{socket_path}", "ps", "-a", "--format", "{{json .}}"])
        except (RuntimeError, subprocess.TimeoutExpired, OSError):
            continue
        reachable.append(source)
        for line in out.splitlines():
            item = json.loads(line)
            containers.append({
                "name": item.get("Names", "?")[:20],
                "state": item.get("State", "?"),
                "status": item.get("Status", "")[:18],
            })
    if not reachable:
        return {"ok": False, "error": "docker offline"}
    containers.sort(key=lambda c: (c["state"] != "running", c["name"]))
    return {
        "ok": True,
        "sources": reachable,
        "running": sum(c["state"] == "running" for c in containers),
        "total": len(containers),
        "containers": containers[:MAX_CONTAINERS],
    }


def github_refresh():
    data = json.loads(_run(["gh", "api", "graphql", "-f", f"query={GITHUB_QUERY}"]))["data"]
    notifications = int(_run(["gh", "api", "notifications", "--jq", "length"]).strip() or 0)
    prs = []
    for node in data["viewer"]["pullRequests"]["nodes"]:
        commits = node["commits"]["nodes"]
        rollup = commits[0]["commit"]["statusCheckRollup"] if commits else None
        prs.append({
            "repo": node["repository"]["name"][:16],
            "number": node["number"],
            "title": node["title"][:40],
            "ci": rollup["state"] if rollup else "NONE",
        })
    return {
        "ok": True,
        "login": data["viewer"]["login"],
        "notifications": notifications,
        "review_requests": data["reviews"]["issueCount"],
        "open_prs": data["viewer"]["pullRequests"]["totalCount"],
        "prs": prs,
    }


def privacy_refresh():
    """Microphone mute and camera state, for the MIC/CAM tags in the header."""
    return {"ok": True, **hud_privacy.status()}


class Integrations:
    def __init__(self):
        self._lock = threading.Lock()
        self._state = {"docker": None, "github": None, "claude": None, "media": None, "maint": None, "nodes": None,
                       "attention": None, "antigravity": None, "privacy": None}
        self._feeds = [
            ("docker", docker_refresh, DOCKER_EVERY_S),
            ("github", github_refresh, GITHUB_EVERY_S),
            ("claude", ClaudeFeed().refresh, CLAUDE_EVERY_S),
            ("antigravity", AntigravityFeed().refresh, ANTIGRAVITY_EVERY_S),
            ("media", media_refresh, MEDIA_EVERY_S),
            ("maint", maint_refresh, MAINT_EVERY_S),
            ("nodes", nodes_refresh, NODES_EVERY_S),
            ("attention", AttentionFeed(on_new=hud_screen.wake_for_attention).refresh, ATTENTION_EVERY_S),
            ("privacy", privacy_refresh, PRIVACY_EVERY_S),
        ]

    def start(self):
        for name, fn, every in self._feeds:
            threading.Thread(target=self._loop, args=(name, fn, every), daemon=True).start()

    def _loop(self, name, fn, every):
        while True:
            try:
                value = fn()
            except Exception as exc:  # one broken feed must not take down the HUD
                value = {"ok": False, "error": str(exc)[:120] or type(exc).__name__}
            value["updated"] = time.time()
            with self._lock:
                self._state[name] = value
            time.sleep(every)

    def snapshot(self):
        with self._lock:
            return dict(self._state)

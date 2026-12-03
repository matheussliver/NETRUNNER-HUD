"""Kill a laptop process from the HUD (the PROC::TOP panel), fkill-style.

Guard rails: only processes owned by the user running the HUD, never a protected
name (desktop session, display server, ssh, the HUD itself), and the name must
still match the PID so a recycled PID is never hit.
"""
import os
import re
import signal

import psutil

SIGNALS = {"TERM": signal.SIGTERM, "KILL": signal.SIGKILL}
PROTECTED_NAMES = {
    "systemd", "init", "dbus-daemon", "dbus-broker", "Xorg", "Xwayland", "cinnamon",
    "cinnamon-session", "cinnamon-launcher", "csd-power", "lightdm", "gnome-keyring-daemon",
    "pipewire", "wireplumber", "pulseaudio", "sshd", "ssh", "ssh-agent", "bash", "zsh", "sh",
}
# command lines are shown on the wall tablet: hide values that look like secrets
SECRET_NAME = re.compile(r"(?i)(token|secret|passw(or)?d|passwd|pwd|api[-_]?key|access[-_]?key|private[-_]?key|"
                         r"auth|credential|cookie|session[-_]?id|bearer)")
URL_PASSWORD = re.compile(r"(://[^/\s:@]+:)[^/\s@]+@")
MASK = "•••"
TERM_GRACE_S = 3  # seconds to wait for the process to exit after a signal


class KillRefused(Exception):
    """The request is valid but the process must not (or cannot) be killed."""


def _hud_family():
    me = psutil.Process()
    return {me.pid, *(p.pid for p in me.parents())}


def refusal_reason(proc):
    """Why this process may not be killed from the HUD, or None if it may."""
    if proc.uids().real != os.getuid():
        return "processo de outro usuário"
    if proc.name() in PROTECTED_NAMES or proc.pid in _hud_family():
        return f"{proc.name()} é protegido"
    return None


def mask_cmdline(args):
    """Join a process's argv, hiding the values of secret-looking flags, variables and URLs."""
    out, hide_next = [], False
    for arg in args:
        if hide_next and not arg.startswith("-"):
            out.append(MASK)
            hide_next = False
            continue
        hide_next = False
        name, eq, _value = arg.partition("=")
        if eq and SECRET_NAME.search(name):
            arg = f"{name}={MASK}"
        elif arg.startswith("-") and SECRET_NAME.search(arg):
            hide_next = True
        elif arg.lower() == "bearer" or arg.lower().endswith(" bearer"):
            hide_next = True
        else:
            arg = re.sub(r"(?i)(bearer\s+)\S+", rf"\g<1>{MASK}", arg)
        out.append(URL_PASSWORD.sub(rf"\g<1>{MASK}@", arg))
    return " ".join(out)


def describe_processes(rows):
    """Details for the PROC::INSPECT view. rows: (pid, cpu_percent, rss_bytes)."""
    total_mem = psutil.virtual_memory().total
    out = []
    for pid, cpu, rss in rows:
        try:
            proc = psutil.Process(pid)
            with proc.oneshot():
                try:
                    cmdline = mask_cmdline(proc.cmdline())
                except psutil.AccessDenied:
                    cmdline = ""
                out.append({
                    "pid": pid,
                    "name": proc.name(),
                    "user": proc.username(),
                    "status": proc.status(),
                    "threads": proc.num_threads(),
                    "started": proc.create_time(),
                    "ppid": proc.ppid(),
                    "cpu": cpu,
                    "mem_mb": round(rss / 2**20),
                    "mem_pct": round(rss / total_mem * 100, 1),
                    "cmdline": cmdline[:600],
                    "refused": refusal_reason(proc),
                })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return out


def kill_process(pid, name, sig_name="TERM"):
    sig = SIGNALS.get(sig_name)
    if sig is None:
        raise ValueError(f"unknown signal {sig_name}")
    try:
        proc = psutil.Process(pid)
        actual = proc.name()
        owner = proc.uids().real
    except psutil.NoSuchProcess:
        raise KillRefused("processo já terminou")
    except psutil.AccessDenied:
        raise KillRefused("sem permissão")
    if actual[:22] != name[:22]:
        raise KillRefused(f"PID {pid} agora é {actual}")
    if owner != os.getuid():
        raise KillRefused("processo de outro usuário")
    if actual in PROTECTED_NAMES or pid in _hud_family():
        raise KillRefused(f"{actual} é protegido")
    try:
        proc.send_signal(sig)
        # KILL is not instant either: give it the same grace before reporting
        proc.wait(timeout=TERM_GRACE_S)
    except psutil.NoSuchProcess:
        pass
    except psutil.TimeoutExpired:
        return {"pid": pid, "name": actual, "signal": sig_name, "alive": True}
    return {"pid": pid, "name": actual, "signal": sig_name, "alive": proc.is_running()}

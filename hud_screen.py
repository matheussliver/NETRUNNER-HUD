"""The tablet's screen follows the laptop: off when it locks, suspends or shuts down, on at unlock.

The tablet stays on the wall charger with "stay awake" on, so without this its
screen would glow all night. Signals come from D-Bus: Cinnamon's screensaver
(ActiveChanged) on the session bus, logind's PrepareForSleep/PrepareForShutdown
on the system bus. A logind "delay" inhibitor holds suspend for the second or
so it takes to reach the tablet, before Wi-Fi goes down.

Signals are read from `gdbus monitor` child processes, one line per signal. A GLib
loop inside the HUD received them many seconds late (the process table sampler
keeps the interpreter busy), and gdbus only reports signals from the real owner
of each name, so another program cannot fake a lock.
"""
import os
import re
import subprocess
import threading
import time

from hud_nodes import SSH_OPTS

TABLET_HOST = "tabletp550"
SEND_TIMEOUT_S = 4  # logind waits at most InhibitDelayMaxSec (5 s by default)
KEYEVENT = {False: "KEYCODE_SLEEP", True: "KEYCODE_WAKEUP"}
# Chrome drops fullscreen when the screen goes off, and only a real touch may bring it back.
# After waking, tap the screen, which the page's JACK-IN overlay covers whenever fullscreen is
# lost, but only if Chrome really is out of fullscreen, so the tap can never land on a panel.
# Bottom-left, not the centre: the centre holds the CLAUDE alarm box, which a tap dismisses.
TAP_X, TAP_Y = 60, 700  # on the 1024x768 screen (`wm size` reports 768x1024, portrait-native)
REJACK = f"sleep 1; dumpsys window policy | grep -q mTopIsFullscreen=false && input tap {TAP_X} {TAP_Y}"
SCREENSAVER = ("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver", "org.cinnamon.ScreenSaver")
LOGIND = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
MONITOR_RESTART_S = 5
ATTENTION_HOLD_S = 120  # how long a Claude alert keeps the tablet lit while the laptop stays locked
_sync = None  # the running ScreenSync, once start() has run
SIGNAL_LINE = re.compile(r"\.(ActiveChanged|PrepareForSleep|PrepareForShutdown) \((true|false),\)")


def parse_signal(line):
    """('ActiveChanged', True) from a `gdbus monitor` line, or None for anything else."""
    match = SIGNAL_LINE.search(line)
    return (match.group(1), match.group(2) == "true") if match else None


def watch(args, handlers):
    """Run a `gdbus monitor` command forever, calling handlers[signal](value) for each signal line."""
    while True:
        try:
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
            for line in proc.stdout:
                event = parse_signal(line)
                if event is None or event[0] not in handlers:
                    continue
                try:
                    handlers[event[0]](event[1])
                except Exception as exc:  # one bad event must not end the watch
                    print(f"tablet screen: {event[0]} handler failed: {exc!r}", flush=True)
            proc.wait()
        except OSError as exc:
            print(f"tablet screen: cannot run {args[0]}: {exc}", flush=True)
        time.sleep(MONITOR_RESTART_S)


def tablet_screen(on):
    """Turn the tablet's screen on or off. Raises RuntimeError if the tablet does not answer."""
    # `input` needs ~3 s to start on this tablet: run it detached so ssh returns in ~0.2 s,
    # well inside the suspend delay, and the tablet finishes the keypress on its own
    script = f"input keyevent {KEYEVENT[on]}" + (f"; {REJACK}" if on else "")
    remote = f"su -c '{script}' </dev/null >/dev/null 2>&1 &"
    result = subprocess.run(["ssh", *SSH_OPTS, TABLET_HOST, remote], capture_output=True, text=True,
                            timeout=SEND_TIMEOUT_S)
    if result.returncode != 0:
        lines = (result.stderr or "ssh failed").strip().splitlines()
        raise RuntimeError(lines[-1][:120] if lines else "ssh failed")


class ScreenSync:
    """Turns laptop events into tablet screen changes, sending each change once."""

    def __init__(self, send, is_locked, inhibitor, timer=threading.Timer):
        self._send = send
        self._is_locked = is_locked
        self._inhibitor = inhibitor
        self._timer = timer
        self._screen_on = None  # unknown until the first change goes through
        self._lock = threading.Lock()
        self._hold_lock = threading.Lock()
        self._hold = None

    def _set(self, on):
        with self._lock:
            if self._screen_on == on:
                return
            try:
                self._send(on)
                self._screen_on = on
                print(f"tablet screen {'on' if on else 'off'}", flush=True)
            except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
                self._screen_on = None  # try again on the next signal
                print(f"tablet screen {'on' if on else 'off'} failed: {exc}", flush=True)

    def on_lock_changed(self, locked):
        self._set(not locked)

    def on_prepare_for_sleep(self, starting):
        if starting:
            self._set(False)
            self._inhibitor.release()
            return
        self._inhibitor.take()
        if not self._is_locked():
            self._set(True)

    def wake_for_attention(self):
        """Light the tablet for a Claude alert while the laptop is locked, then let it sleep again."""
        if not self._is_locked():
            return  # unlocked: the screen is already on
        self._set(True)
        with self._hold_lock:
            if self._hold is not None:
                self._hold.cancel()
            self._hold = self._timer(ATTENTION_HOLD_S, self._end_attention)
            self._hold.daemon = True
            self._hold.start()

    def _end_attention(self):
        if self._is_locked():  # unlocked meanwhile: the user is back, keep the screen on
            self._set(False)

    def on_prepare_for_shutdown(self, starting):
        if starting:
            self._set(False)
            self._inhibitor.release()


class LogindDelay:
    """A logind delay inhibitor: suspend and shutdown wait until it is released."""

    def __init__(self, system_bus):
        self._manager = system_bus.get_object(*LOGIND[:2], introspect=False)
        self._fd = None

    def take(self):
        if self._fd is not None:
            return
        reply = self._manager.Inhibit("sleep:shutdown", "NETRUNNER HUD", "apagar a tela do tablet", "delay",
                                      dbus_interface=LOGIND[2])
        self._fd = reply.take()

    def release(self):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


def wake_for_attention():
    """Called by the attention feed; a no-op until start() has run."""
    if _sync is not None:
        _sync.wake_for_attention()


def start():  # pragma: no cover - needs the real desktop session and logind
    """Watch lock, suspend and shutdown in background threads."""
    import dbus

    # private connections without a main loop: only blocking calls, never shared with the media feed
    session = dbus.bus.BusConnection(dbus.bus.BUS_SESSION)
    system = dbus.bus.BusConnection(dbus.bus.BUS_SYSTEM)
    saver = dbus.Interface(session.get_object(*SCREENSAVER[:2], introspect=False), SCREENSAVER[2])
    inhibitor = LogindDelay(system)
    inhibitor.take()
    sync = ScreenSync(send=tablet_screen, is_locked=lambda: bool(saver.GetActive()), inhibitor=inhibitor)
    global _sync
    _sync = sync

    monitors = (
        (["gdbus", "monitor", "--session", "--dest", SCREENSAVER[0], "--object-path", SCREENSAVER[1]],
         {"ActiveChanged": sync.on_lock_changed}),
        (["gdbus", "monitor", "--system", "--dest", LOGIND[0], "--object-path", LOGIND[1]],
         {"PrepareForSleep": sync.on_prepare_for_sleep, "PrepareForShutdown": sync.on_prepare_for_shutdown}),
    )
    for args, handlers in monitors:
        threading.Thread(target=watch, args=(args, handlers), name="tablet-screen", daemon=True).start()
    print("tablet screen sync listening", flush=True)

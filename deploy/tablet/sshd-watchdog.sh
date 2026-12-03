#!/system/bin/sh
# Termux's sshd (port 8022) is the only remote way into this tablet: adb is closed to
# the network (adb-wifi.sh). Android sometimes kills Termux, and with it sshd, and
# sshd can also hang: the port still accepts connections but never answers. This runs
# as root from Magisk, outside Termux. When sshd stops greeting with "SSH-" twice in a
# row, it kills any leftover sshd and asks Termux:Boot to run its boot scripts again
# (~/.termux/boot/start-sshd), just as at power-on.
# Pass "now" to skip the startup wait when starting it by hand.
CHECK_S=30
PROBE_S=10  # how long sshd may take to greet; it is slow while the tablet is busy
BB=/data/adb/magisk/busybox  # Magisk's busybox brings nc; Android's toybox has none

greets() {
  # keep stdin open for PROBE_S so nc waits for the banner instead of quitting early
  [ "$( (sleep "$PROBE_S") | "$BB" nc -w "$PROBE_S" 127.0.0.1 8022 2>/dev/null | "$BB" head -c 4)" = "SSH-" ]
}

until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 5; done
[ "$1" = now ] || sleep 120  # Termux:Boot starts sshd by itself after boot
misses=0
while true; do
  if greets; then
    misses=0
  else
    misses=$((misses + 1))
  fi
  if [ "$misses" -ge 2 ]; then
    log -t sshd-watchdog "sshd is down or not answering, restarting it through Termux:Boot"
    "$BB" pkill -9 -x sshd  # -9: a hung or stopped sshd ignores a plain TERM
    am broadcast -a android.intent.action.BOOT_COMPLETED -n com.termux.boot/.BootReceiver >/dev/null 2>&1
    misses=0
    sleep 60  # give Termux time to start
  fi
  sleep "$CHECK_S"
done

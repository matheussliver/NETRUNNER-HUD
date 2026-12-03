#!/system/bin/sh
# Termux's sshd (port 8022) is the only remote way into this tablet: adb is closed to
# the network (adb-wifi.sh). Android sometimes kills Termux, and with it sshd. This runs
# as root from Magisk, outside Termux, and when 8022 stops listening it asks Termux:Boot
# to run its boot scripts again (~/.termux/boot/start-sshd), just as at power-on.
# Pass "now" to skip the startup wait when starting it by hand.
CHECK_S=30
until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 5; done
[ "$1" = now ] || sleep 120  # Termux:Boot starts sshd by itself after boot
while true; do
  if ! netstat -ltn 2>/dev/null | grep -q ':8022 '; then
    log -t sshd-watchdog "sshd is down, re-running Termux:Boot"
    am broadcast -a android.intent.action.BOOT_COMPLETED -n com.termux.boot/.BootReceiver >/dev/null 2>&1
    sleep 60  # give Termux time to start
  fi
  sleep "$CHECK_S"
done

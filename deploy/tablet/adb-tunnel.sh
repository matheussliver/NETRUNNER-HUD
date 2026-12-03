#!/bin/sh
# adb to the tablet through SSH: its firewall only accepts adb from the tablet itself.
# Usage: deploy/tablet/adb-tunnel.sh   then   adb -s 127.0.0.1:15555 ...
# 15555 is outside 5555-5585, which the adb server scans for emulators.
set -e
PORT=15555
tunnel() {
  # keepalive: after a tablet reboot or Wi-Fi drop the tunnel exits instead of lingering
  ssh -f -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    -L "127.0.0.1:$PORT:127.0.0.1:5555" tabletp550
}
ss -ltn "sport = :$PORT" | grep -q LISTEN || tunnel
if ! adb connect "127.0.0.1:$PORT" | grep -q "connected to"; then
  # a stale tunnel from before: replace it once
  pkill -f "^ssh .*-L 127.0.0.1:$PORT:" || true
  sleep 1
  tunnel
  adb connect "127.0.0.1:$PORT"
fi

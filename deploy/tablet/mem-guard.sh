#!/system/bin/sh
# With 2 GB of RAM, apps the tablet is not showing (Kindle, YouTube, Maps, Play Store...)
# stay cached in memory, and Android squeezes them into zram instead of closing them.
# Over hours the tablet thrashes and freezes, HUD included. This runs as root from Magisk:
# when memory runs low it closes the cached background apps with "am kill-all", which
# never touches the app on screen (Chrome with the HUD) or Termux and its sshd.
# It also logs memory over time, to tell a slow leak in the HUD page from a busy tablet.
# Pass "now" to skip the startup wait when starting it by hand.
CHECK_S=60
COOLDOWN_S=600           # closed apps restart on their own; do not fight them every minute
SWAP_HIGH_KB=358400      # 350 MB of zram in use
AVAIL_LOW_KB=307200      # MemFree + Cached under 300 MB
LOG=/data/local/tmp/mem-guard.log
LOG_MAX_B=262144
LOG_EVERY=10             # write a status line every 10 checks even when nothing happens
BB=/data/adb/magisk/busybox

kb() { "$BB" awk -v k="$1:" '$1 == k { print $2 }' /proc/meminfo; }

hud_rss_kb() {  # Chrome's tab renderers; with only the HUD open, that is the HUD page
  total=0
  for pid in $("$BB" pgrep -f 'com.android.chrome:sandboxed_process'); do
    rss=$("$BB" awk '$1 == "VmRSS:" { print $2 }' "/proc/$pid/status" 2>/dev/null)
    total=$((total + ${rss:-0}))
  done
  echo "$total"
}

note() {
  [ "$("$BB" stat -c %s "$LOG" 2>/dev/null || echo 0)" -gt "$LOG_MAX_B" ] \
    && "$BB" tail -c $((LOG_MAX_B / 2)) "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
  echo "$(date '+%F %T') up=$("$BB" cut -d. -f1 /proc/uptime)s free=${free}k cached=${cached}k swap=${swap}k hud=$(hud_rss_kb)k $1" >> "$LOG"
}

until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 5; done
[ "$1" = now ] || sleep 180  # let the boot rush settle first
last_kill=-$COOLDOWN_S
n=0
while true; do
  free=$(kb MemFree); cached=$(kb Cached)
  swap=$(( $(kb SwapTotal) - $(kb SwapFree) ))
  now=$("$BB" cut -d. -f1 /proc/uptime)
  if { [ "$swap" -gt "$SWAP_HIGH_KB" ] || [ $((free + cached)) -lt "$AVAIL_LOW_KB" ]; } \
      && [ $((now - last_kill)) -ge "$COOLDOWN_S" ]; then
    before="free=${free}k swap=${swap}k"
    am kill-all >/dev/null 2>&1
    last_kill=$now
    sleep 5
    free=$(kb MemFree); cached=$(kb Cached); swap=$(( $(kb SwapTotal) - $(kb SwapFree) ))
    note "kill-all (before: $before)"
    log -t mem-guard "memory low, closed cached background apps"
    n=1
  else
    [ $((n % LOG_EVERY)) -eq 0 ] && note "ok"
    n=$((n + 1))
  fi
  sleep "$CHECK_S"
done

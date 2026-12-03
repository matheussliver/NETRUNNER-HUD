#!/system/bin/sh
# Wireless adb on port 5555 + Wi-Fi without power saving, after boot.
# adbd listens on every interface, and this tablet is rooted, so the firewall lets
# only the tablet itself (loopback) reach it: from the laptop, go through SSH with
# deploy/tablet/adb-tunnel.sh. SSH itself (port 8022) is not touched.
until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 5; done
# firewall first, so port 5555 is never open to the network, not even for a moment
for ipt in iptables ip6tables; do
  $ipt -N adb_local_only 2>/dev/null
  $ipt -F adb_local_only
  $ipt -A adb_local_only -i lo -j RETURN
  $ipt -A adb_local_only -j DROP
  $ipt -C INPUT -p tcp --dport 5555 -j adb_local_only 2>/dev/null ||
    $ipt -I INPUT 1 -p tcp --dport 5555 -j adb_local_only
done
setprop service.adb.tcp.port 5555
stop adbd; start adbd
iw dev wlan0 set power_save off 2>/dev/null
settings put global wifi_sleep_policy 2

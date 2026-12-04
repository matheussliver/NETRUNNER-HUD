#!/bin/sh
# Install the camera helper and a sudo rule that lets only you run "netrunner-camera on"
# and "netrunner-camera off" without a password. Run once: sudo deploy/camera/install.sh
set -eu
[ "$(id -u)" = 0 ] || { echo "rode com sudo: sudo $0" >&2; exit 1; }
USER_NAME=${SUDO_USER:?rode com sudo a partir do seu usuário}
HERE=$(dirname "$(readlink -f "$0")")
HELPER=/usr/local/sbin/netrunner-camera
RULE=/etc/sudoers.d/netrunner-camera

install -o root -g root -m 755 "$HERE/netrunner-camera" "$HELPER"
TMP=$(mktemp)
printf '%s ALL=(root) NOPASSWD: %s on, %s off\n' "$USER_NAME" "$HELPER" "$HELPER" > "$TMP"
visudo -cf "$TMP" >/dev/null  # never install a rule that would break sudo
install -o root -g root -m 440 "$TMP" "$RULE"
rm -f "$TMP"
echo "pronto: $HELPER e $RULE instalados para $USER_NAME"

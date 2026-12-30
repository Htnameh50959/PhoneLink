#!/usr/bin/env bash
# Removes what install.sh added (your notification history in ~/.local/share/phone-notify is kept).
set -uo pipefail
systemctl --user disable --now phone-notify.service 2>/dev/null
gnome-extensions disable phone-link@hemanth 2>/dev/null
rm -f "$HOME/.config/systemd/user/phone-notify.service" \
      "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/phonelink-receiver.desktop" \
      "$HOME/.local/share/applications/com.notifybridge.PhoneNotify.desktop" \
      "$HOME/.local/share/icons/hicolor/scalable/apps/com.notifybridge.PhoneNotify.svg"
rm -rf "$HOME/.local/share/gnome-shell/extensions/phone-link@hemanth"
systemctl --user daemon-reload
# The .deb package uses the same rule: leave it when that is installed
[ -d /usr/share/phonelink ] || bash "$(dirname "$0")/install-control.sh" --remove
echo "PhoneLink removed."

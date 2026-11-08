#!/usr/bin/env bash
# Installs Phone Notify for this user: app-menu entry, icon, and a background
# service that starts at login. No sudo needed.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
UNITS="$HOME/.config/systemd/user"
mkdir -p "$APPS" "$ICONS" "$UNITS"

sed "s|@DIR@|$DIR|g" "$DIR/data/phone-notify.service" > "$UNITS/phone-notify.service"
sed "s|@DIR@|$DIR|g" "$DIR/data/com.notifybridge.PhoneNotify.desktop" > "$APPS/com.notifybridge.PhoneNotify.desktop"
cp "$DIR/data/com.notifybridge.PhoneNotify.svg" "$ICONS/"
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$APPS" 2>/dev/null || true

systemctl --user daemon-reload
systemctl --user enable --now phone-notify.service
echo "Installed. Open “Phone Notify” from your app menu. The receiver is running and starts at every login."

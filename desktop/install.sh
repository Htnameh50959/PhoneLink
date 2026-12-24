#!/usr/bin/env bash
# Installs PhoneLink for this user: app-menu entry, icon, and a background
# service that starts at login. No sudo needed.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
UNITS="$HOME/.config/systemd/user"
EXTENSIONS="$HOME/.local/share/gnome-shell/extensions/phone-link@hemanth"
mkdir -p "$APPS" "$ICONS" "$UNITS"

sed "s|@DIR@|$DIR|g" "$DIR/data/phone-notify.service" > "$UNITS/phone-notify.service"
sed "s|@DIR@|$DIR|g" "$DIR/data/com.notifybridge.PhoneNotify.desktop" > "$APPS/com.notifybridge.PhoneNotify.desktop"
cp "$DIR/data/com.notifybridge.PhoneNotify.svg" "$ICONS/"
if command -v gnome-extensions >/dev/null 2>&1; then
    mkdir -p "$EXTENSIONS"
    gnome-extensions disable phone-link@hemanth >/dev/null 2>&1 || true
    cp "$DIR/gnome-extension/metadata.json" "$DIR/gnome-extension/extension.js" \
       "$DIR/gnome-extension/prefs.js" "$DIR/gnome-extension/shortcuts.js" "$DIR/gnome-extension/action.py" \
       "$DIR/gnome-extension/stylesheet.css" "$EXTENSIONS/"
    mkdir -p "$EXTENSIONS/schemas"
    cp "$DIR/gnome-extension/schemas/org.gnome.shell.extensions.phone-link.gschema.xml" \
       "$EXTENSIONS/schemas/"
    glib-compile-schemas "$EXTENSIONS/schemas"
    cp "$DIR/notification_policy.py" "$EXTENSIONS/"
    gnome-extensions enable phone-link@hemanth \
        || echo "PhoneLink top-bar menu could not be enabled. Check it in the Extensions app."
fi
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$APPS" 2>/dev/null || true

systemctl --user daemon-reload
systemctl --user enable --now phone-notify.service
echo "Installed. The PhoneLink receiver is running now and starts at each graphical login."
echo "After pairing the phone and selecting this computer in the PhoneLink app, it reconnects automatically."

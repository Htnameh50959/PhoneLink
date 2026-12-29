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
# GNOME only finds new extensions at login, so then put it on the list directly
gnome-extensions enable "phone-link@hemanth" 2>/dev/null || python3 - "phone-link@hemanth" <<'PY' || echo "Couldn't turn the extension on: do it in the Extensions app after logging in again."
import ast, subprocess, sys
get = ["gsettings", "get", "org.gnome.shell", "enabled-extensions"]
on = ast.literal_eval(subprocess.check_output(get, text=True).replace("@as ", "").strip())
if sys.argv[1] not in on:
    subprocess.check_call(["gsettings", "set", "org.gnome.shell", "enabled-extensions", str(on + [sys.argv[1]])])
PY
fi
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$APPS" 2>/dev/null || true

# GNOME starts the service at login. Desktops that don't tell systemd about the login (Cinnamon) need this.
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
mkdir -p "$AUTOSTART"
cp "$DIR/data/phonelink-receiver.desktop" "$AUTOSTART/"

systemctl --user daemon-reload
systemctl --user enable --now phone-notify.service
echo "Installed. The PhoneLink receiver is running now and starts at each graphical login."
echo "After pairing the phone and selecting this computer in the PhoneLink app, it reconnects automatically."

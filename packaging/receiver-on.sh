#!/bin/sh
# Runs at login and when PhoneLink opens: turns the receiver on, once for each user (off in
# Settings sticks), and starts it on desktops that don't tell systemd about the login (Cinnamon).
unit=phone-notify.service
done="${XDG_STATE_HOME:-$HOME/.local/state}/phonelink/receiver-on"
if [ ! -e "$done" ]; then
    systemctl --user daemon-reload
    systemctl --user enable "$unit" && mkdir -p "${done%/*}" && : >"$done"
fi
systemctl --user is-enabled -q "$unit" || exit 0
case "${XDG_CURRENT_DESKTOP:-}" in
    *GNOME*) ;;
    *) for v in DISPLAY XAUTHORITY WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE; do
           eval "[ -n \"\${$v:-}\" ]" && systemctl --user import-environment "$v"
       done ;;
esac
systemctl --user start "$unit"

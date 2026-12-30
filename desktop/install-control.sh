#!/usr/bin/env bash
# One-time setup for the phone's touchpad and keyboard on desktops without GNOME (GleamOS):
# lets the person at this computer make a virtual mouse and keyboard through /dev/uinput.
# The .deb package does the same by itself. Needs sudo once; survives restarts.
#   install-control.sh            turn it on
#   install-control.sh --needed   is it needed here and not there yet? (changes nothing)
#   install-control.sh --remove   take it away
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
RULE=/etc/udev/rules.d/60-phonelink-uinput.rules
MODULE=/etc/modules-load.d/phonelink-uinput.conf
as_root() { if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi; }
apply() {
    as_root udevadm control --reload
    as_root udevadm trigger --settle --subsystem-match=misc --sysname-match=uinput
}
case "${1:-}" in
    --needed)
        # GNOME has its own way, so a computer with only GNOME doesn't get this access
        if command -v gnome-shell >/dev/null 2>&1 && ! command -v cutefish-compositor >/dev/null 2>&1; then exit 1; fi
        [ ! -e "$RULE" ] || [ ! -w /dev/uinput ] ;;
    --remove)
        [ -e "$RULE" ] || [ -e "$MODULE" ] || exit 0
        as_root rm -f "$RULE" "$MODULE"
        apply ;;
    "")
        as_root install -D -m 644 "$DIR/../packaging/60-phonelink-uinput.rules" "$RULE"
        as_root mkdir -p "${MODULE%/*}"
        echo uinput | as_root tee "$MODULE" >/dev/null
        as_root modprobe uinput
        apply
        [ -w /dev/uinput ] || echo "Restart the computer to finish." ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
esac

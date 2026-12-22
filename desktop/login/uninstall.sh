#!/bin/bash
# Remove PhoneLink login unlock and put the login screen back to password only.
# Works from a text console too (Ctrl+Alt+F3): sudo bash desktop/login/uninstall.sh
set -uo pipefail
if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo: sudo bash $0" >&2
    exit 1
fi
PAM=/etc/pam.d/gdm-password
if [ -f "$PAM.phonelink-backup" ]; then
    cp -p "$PAM.phonelink-backup" "$PAM" && rm -f "$PAM.phonelink-backup"
else
    sed -i '\#/usr/local/lib/phonelink-login/pam-check#d' "$PAM"
fi
systemctl disable --now phonelink-login.service 2>/dev/null
rm -f /etc/systemd/system/phonelink-login.service /usr/local/sbin/phonelink-login
rm -rf /usr/local/lib/phonelink-login /run/phonelink-login
systemctl daemon-reload
if [ "${1:-}" = "--forget" ]; then
    rm -rf /etc/phonelink-login
    echo "Removed, including the phone's registered key."
else
    echo "Removed. The phone's registered key stays in /etc/phonelink-login (--forget deletes it)."
fi

#!/bin/bash
# PhoneLink login unlock: install (as root).
#
#   sudo bash desktop/login/install.sh          service only: nothing about login changes yet
#   sudo phonelink-login enroll                 then confirm on the phone (registers its key)
#   sudo bash desktop/login/install.sh --pam    let an approval from the phone log you in
#
# Undo: sudo bash desktop/login/uninstall.sh. If the login screen ever misbehaves,
# press Ctrl+Alt+F3, log in there with your password (that path is untouched),
# and run the uninstall script.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo: sudo bash $0 $*" >&2
    exit 1
fi
USER_NAME="${SUDO_USER:-}"
# From the PhoneLink window the password dialog is pkexec, which says who asked differently
if [ -z "$USER_NAME" ] && [ -n "${PKEXEC_UID:-}" ]; then
    USER_NAME="$(getent passwd "$PKEXEC_UID" | cut -d: -f1)"
fi
if [ -z "$USER_NAME" ] || [ "$USER_NAME" = root ]; then
    echo "Run it with sudo from your own account, so it knows whose login to unlock." >&2
    exit 1
fi
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB=/usr/local/lib/phonelink-login
CONF=/etc/phonelink-login
PAM=/etc/pam.d/gdm-password
LINE="auth sufficient pam_exec.so quiet $LIB/pam-check"

/usr/bin/python3 -I -c "import cryptography, dbus, gi" || {
    echo "Needs python3-cryptography, python3-dbus and python3-gi (apt install them)." >&2
    exit 1
}

# Root-owned copies: never run from the project folder, which your account can change.
install -d -o root -g root -m 0755 "$LIB"
install -o root -g root -m 0755 "$DIR/phonelink_login.py" "$LIB/phonelink-login"
install -o root -g root -m 0755 "$DIR/pam_check.py" "$LIB/pam-check"
ln -sf "$LIB/phonelink-login" /usr/local/sbin/phonelink-login

install -d -o root -g root -m 0700 "$CONF"
if [ ! -f "$CONF/config.json" ]; then
    # The phones PhoneLink already trusts (their Bluetooth addresses); keys come at enroll.
    /usr/bin/python3 -I - "$USER_NAME" "$USER_HOME/.local/share/phone-notify/trusted.json" "$CONF/config.json" <<'PY'
import json, os, sys
user, trusted, out = sys.argv[1:]
phones = {}
try:
    data = json.load(open(trusted)).get("phones", {})
    phones = {k.upper(): {} for k, v in data.items() if not (isinstance(v, dict) and v.get("pending"))}
except (OSError, ValueError, AttributeError):
    pass
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({"user": user, "phones": phones}, f, indent=2)
print(f"Login unlock for {user}; phones: {', '.join(phones) or 'none yet (pair one in PhoneLink first)'}")
PY
fi

cat > /etc/systemd/system/phonelink-login.service <<EOF
[Unit]
Description=PhoneLink login unlock (approve logins from the paired phone)
After=bluetooth.service
Wants=bluetooth.service

[Service]
ExecStart=$LIB/phonelink-login serve
Restart=on-failure
RestartSec=5
RuntimeDirectory=phonelink-login
RuntimeDirectoryMode=0700
RuntimeDirectoryPreserve=no
NoNewPrivileges=yes
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now phonelink-login.service
systemctl restart phonelink-login.service
echo "Service running: $(systemctl is-active phonelink-login.service)"

if [ "${1:-}" = "--pam" ]; then
    if grep -qF "$LIB/pam-check" "$PAM"; then
        echo "The login screen already accepts phone approvals."
    else
        [ -f "$PAM.phonelink-backup" ] || cp -p "$PAM" "$PAM.phonelink-backup"
        # Before the password check, after "not root": only GDM's password login and
        # lock screen. Never common-auth (that would cover sudo, su and polkit too).
        /usr/bin/python3 -I - "$PAM" "$LINE" <<'PY'
import sys
path, line = sys.argv[1:]
lines = open(path).read().splitlines(keepends=True)
at = next(i for i, l in enumerate(lines) if l.strip().startswith("@include common-auth"))
lines.insert(at, line + "\n")
open(path, "w").writelines(lines)
PY
        echo "Login screen: approve on the phone, then click your name (backup: $PAM.phonelink-backup)."
    fi
else
    echo
    echo "Next: sudo phonelink-login enroll   (then confirm on the phone)"
    echo "Then: sudo bash $0 --pam"
fi

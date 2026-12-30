#!/usr/bin/env bash
# Linux and Windows on one computer: at every start of Linux, take over the Bluetooth
# keys Windows made, so the phone connects in both. Also lets the phone restart this computer
# in Windows (switch_system.py). Asks for your password once.
#   sudo ./install-dualboot.sh            sudo ./install-dualboot.sh --remove
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run it with sudo: sudo $0 $*" >&2; exit 1; }
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
LIB=/usr/local/lib/phonelink
UNIT=/etc/systemd/system/phonelink-dualboot.service
SWITCH=/etc/systemd/system/phonelink-switch@.service
RULE=/etc/polkit-1/rules.d/60-phonelink-switch.rules
if [[ "${1:-}" == --remove ]]; then
    systemctl disable phonelink-dualboot.service 2>/dev/null || true
    rm -f "$UNIT" "$SWITCH" "$RULE" "$LIB/switch_system.py" "$LIB/dualboot_bluetooth.py" /var/lib/phonelink/dualboot.json
    systemctl daemon-reload
    echo "Removed. The keys stay as they are."
    exit 0
fi
# Restarting in Windows. The .deb package brings its own copy of these files.
if [[ -f "$HERE/../packaging/phonelink-switch@.service" && ! -e /usr/lib/systemd/system/phonelink-switch@.service ]]; then
    if ! command -v efibootmgr >/dev/null && command -v apt-get >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y efibootmgr >/dev/null || echo "Restarting in Windows needs the package efibootmgr" >&2
    fi
    install -D -m 0644 "$HERE/switch_system.py" "$LIB/switch_system.py"     # only root can change it: it runs as root
    sed "s|@DIR@|$LIB|" "$HERE/../packaging/phonelink-switch@.service" >"$SWITCH"
    install -D -m 0644 "$HERE/../packaging/60-phonelink-switch.rules" "$RULE"
    systemctl daemon-reload
fi
if ! /usr/bin/python3 -I -c "import hivex" 2>/dev/null; then
    command -v apt-get >/dev/null || { echo "Install hivex for Python first" >&2; exit 1; }
    DEBIAN_FRONTEND=noninteractive apt-get install -y python3-hivex >/dev/null || {
        apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y python3-hivex >/dev/null; }
fi
# A copy only root can change: it runs as root
install -D -m 0644 "$HERE/dualboot_bluetooth.py" "$LIB/dualboot_bluetooth.py"
cat >"$UNIT" <<EOF
[Unit]
Description=PhoneLink: share Bluetooth pairings with Windows on this computer
After=local-fs.target bluetooth.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I $LIB/dualboot_bluetooth.py --auto

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable phonelink-dualboot.service 2>/dev/null
/usr/bin/python3 -I "$LIB/dualboot_bluetooth.py" --auto

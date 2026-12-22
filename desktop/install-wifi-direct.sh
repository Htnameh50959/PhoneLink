#!/usr/bin/env bash
# One-time setup for fast transfers: installs the small root helper that starts
# Wi-Fi Direct on this computer when the phone needs it. Run with sudo:
#   sudo ./install-wifi-direct.sh
set -euo pipefail
cd "$(dirname "$0")"

if [[ $EUID -ne 0 ]]; then
  echo "Run it with sudo:  sudo $0" >&2
  exit 1
fi
USER_NAME="${SUDO_USER:-}"
# From the PhoneLink window the password dialog is pkexec, which says who asked differently
if [ -z "$USER_NAME" ] && [ -n "${PKEXEC_UID:-}" ]; then
    USER_NAME="$(getent passwd "$PKEXEC_UID" | cut -d: -f1)"
fi
if [[ -z "$USER_NAME" || "$USER_NAME" == root ]]; then
  echo "Run it with sudo from your normal account (so the helper knows who may use it)." >&2
  exit 1
fi

for cmd in dnsmasq ip iw python3; do
  command -v "$cmd" >/dev/null || { echo "Missing: $cmd (sudo apt install dnsmasq-base iw iproute2)" >&2; exit 1; }
done
python3 -c "import dbus" 2>/dev/null || { echo "Missing python3-dbus (sudo apt install python3-dbus)" >&2; exit 1; }

install -d /usr/local/lib/notifybridge
install -m 0755 p2p_helper.py /usr/local/lib/notifybridge/p2p_helper.py

cat > /etc/systemd/system/notifybridge-p2p.service <<UNIT
[Unit]
Description=PhoneLink Wi-Fi Direct helper (fast phone transfers)
After=NetworkManager.service wpa_supplicant.service
Wants=wpa_supplicant.service

[Service]
ExecStart=/usr/bin/python3 -u /usr/local/lib/notifybridge/p2p_helper.py --user ${USER_NAME}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable notifybridge-p2p.service
systemctl restart notifybridge-p2p.service  # pick up a new version
sleep 1
systemctl --no-pager --lines=3 status notifybridge-p2p.service || true
echo
echo "Done. Wi-Fi Direct starts only while the phone is sending or receiving files."

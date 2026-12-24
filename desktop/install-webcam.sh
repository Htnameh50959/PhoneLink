#!/usr/bin/env bash
# One-time setup for "phone as webcam": a virtual camera device that PhoneLink
# writes the phone's camera into, and that any app (browser, Zoom, OBS, GNOME
# Camera through PipeWire) can open. Needs sudo once; survives reboots.
set -euo pipefail
NR=${PHONELINK_VIDEO_NR:-10}
if ! modinfo v4l2loopback >/dev/null 2>&1; then
    echo "Installing v4l2loopback…"
    sudo apt-get install -y v4l2loopback-dkms v4l2loopback-utils
fi
OPTIONS="devices=1 video_nr=$NR card_label=\"PhoneLink Camera\" exclusive_caps=1"
echo "options v4l2loopback $OPTIONS" | sudo tee /etc/modprobe.d/phonelink-webcam.conf >/dev/null
echo "v4l2loopback" | sudo tee /etc/modules-load.d/phonelink-webcam.conf >/dev/null
if lsmod | grep -q '^v4l2loopback'; then
    sudo modprobe -r v4l2loopback || echo "v4l2loopback is in use; reboot to apply the PhoneLink options."
fi
sudo modprobe v4l2loopback devices=1 video_nr="$NR" card_label="PhoneLink Camera" exclusive_caps=1
echo "Ready: /dev/video$NR is \"PhoneLink Camera\". Start the webcam from PhoneLink → Camera & Mic."

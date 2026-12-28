#!/usr/bin/env bash
# PhoneLink: set up everything, step by step.
#
#   ./setup.sh            asks before each step
#   ./setup.sh --yes      every step, no questions (sudo still asks for your password)
#   ./setup.sh STEP...    only those steps: deps app phone clipboard wifi webcam login remote
#
# Steps
#   deps       the packages PhoneLink needs, only the missing ones (sudo; apt: Ubuntu, Mint, Debian)
#   app        the computer side: receiver, PhoneLink in the app menu, top-bar menu (no sudo)
#   phone      install the phone app over USB (adb), newest build available
#   clipboard  one-time phone permissions over USB: copies reach the computer by themselves,
#              Accessibility only while controlling (payment apps stay happy)
#   wifi       Wi-Fi Direct helper for fast file transfers (sudo)
#   webcam     phone as webcam: virtual camera device (sudo)
#   login      unlock at the login screen from the phone (sudo; asks before touching login)
#   remote     reach this computer over the internet (free Cloudflare account, no sudo or domain;
#              log in first: npx wrangler login)
#
# Every step can run again safely. All but deps are also buttons in PhoneLink ›
# Settings › Setup guide (computer) and Setup guide (phone).
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG=com.notifybridge
YES=0
STEPS=()
for arg in "$@"; do
    case "$arg" in
        -y|--yes) YES=1 ;;
        -h|--help) sed -n '2,21p' "$0"; exit 0 ;;
        deps|app|phone|clipboard|wifi|webcam|login|remote) STEPS+=("$arg") ;;
        *) echo "Unknown step: $arg (see ./setup.sh --help)" >&2; exit 2 ;;
    esac
done
if [ ${#STEPS[@]} -eq 0 ]; then
    STEPS=(deps app phone clipboard wifi webcam login remote)
    PICKED=0
else
    PICKED=1
    YES=1   # named on the command line: no need to ask again
fi

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
ask() {
    [ "$YES" -eq 1 ] && return 0
    local reply
    read -r -p "  $1 [Y/n] " reply
    [[ -z "$reply" || "$reply" =~ ^[Yy] ]]
}
# What the computer side uses. Without the first group PhoneLink doesn't start or connect;
# each package in the second is for one feature.
NEEDED=(python3 python3-gi python3-gi-cairo python3-dbus python3-qrcode python3-cryptography python3-websockets
        bluez libnotify-bin gir1.2-gtk-3.0 gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-ayatanaappindicator3-0.1
        libglib2.0-bin xdg-utils)
EXTRAS=(gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-tools gstreamer1.0-libav
        gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly
        gstreamer1.0-pipewire           # phone screen, camera, remote control
        adb                             # the phone over USB
        network-manager avahi-daemon avahi-utils dnsmasq-base iw iproute2   # Wi-Fi transfers, finding devices
        wl-clipboard xclip              # clipboard on Wayland and X11
        playerctl pulseaudio-utils      # media keys, phone as microphone
        zenity)                         # file pickers
missing() {
    local p
    for p in "$@"; do
        [ "$(dpkg-query -W -f='${db:Status-Status}' "$p" 2>/dev/null)" = installed ] || echo "$p"
    done
}
as_root() { if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi; }
APT_FRESH=0
# Installs those of the named packages that aren't there yet.
get() {
    local want=() known=() p
    mapfile -t want < <(missing "$@")
    [ ${#want[@]} -eq 0 ] && return 0
    if [ "$APT_FRESH" -eq 0 ]; then
        as_root apt-get update -qq || warn "Couldn't refresh the package lists; trying with the ones here"
        APT_FRESH=1
    fi
    for p in "${want[@]}"; do
        if [ -n "$(apt-cache madison "$p" 2>/dev/null)" ]; then known+=("$p"); else warn "Not offered by this system: $p"; fi
    done
    [ ${#known[@]} -eq 0 ] || as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y "${known[@]}" || return 1
    [ -z "$(missing "$@")" ]
}
phone_ready() {
    if ! command -v adb >/dev/null; then
        command -v apt-get >/dev/null && ask "adb is needed for this. Install it? (sudo)" && get adb
        command -v adb >/dev/null || { warn "adb isn't installed (package adb or android-tools)"; return 1; }
    fi
    if ! adb get-state >/dev/null 2>&1; then
        warn "No phone over USB. Plug it in with USB debugging on (Developer options), allow this computer, then run: ./setup.sh ${1:-phone}"
        return 1
    fi
}
RESULTS=()
note() { RESULTS+=("$1"); }

step_deps() {
    bold "1. Packages PhoneLink needs"
    if ! command -v apt-get >/dev/null; then
        warn "Only apt systems (Ubuntu, Mint, Debian) are handled. Install these packages' equivalents yourself:"
        echo "    ${NEEDED[*]} ${EXTRAS[*]}" | fold -s -w 100
        note "deps: install them yourself (no apt here)"; return
    fi
    local want
    want="$(missing "${NEEDED[@]}" "${EXTRAS[@]}")"
    if [ -z "$want" ]; then ok "All installed already"; note "deps: done"; return; fi
    echo "  Missing: $(tr '\n' ' ' <<<"$want")"
    ask "Install them? (sudo)" || { note "deps: skipped"; return; }
    # Separately, so a feature's package that can't be installed doesn't stop the app itself.
    if ! get "${NEEDED[@]}"; then warn "Some required packages are missing: $(missing "${NEEDED[@]}" | tr '\n' ' ')"; note "deps: FAILED"; return; fi
    if ! get "${EXTRAS[@]}"; then warn "PhoneLink works, but some features need: $(missing "${EXTRAS[@]}" | tr '\n' ' ')"; note "deps: done, some optional ones missing"; return; fi
    ok "Installed"; note "deps: done"
}

step_app() {
    bold "2. PhoneLink on this computer"
    ask "Install or update the receiver and the PhoneLink app?" || { note "app: skipped"; return; }
    if bash "$DIR/desktop/install.sh"; then
        systemctl --user restart phone-notify.service 2>/dev/null
        ok "Receiver running; PhoneLink is in the app menu"
        note "app: done"
    else
        warn "desktop/install.sh failed"; note "app: FAILED"
    fi
}

step_phone() {
    bold "3. PhoneLink on the phone"
    phone_ready phone || { note "phone: no phone connected"; return; }
    local built="$DIR/android/app/build/outputs/apk/debug/app-debug.apk" apk="$DIR/NotifyBridge.apk"
    [ -f "$built" ] && { [ ! -f "$apk" ] || [ "$built" -nt "$apk" ]; } && apk="$built"
    [ -f "$apk" ] || { warn "No APK found. Build it: (cd android && ./gradlew assembleDebug)"; note "phone: no APK"; return; }
    ask "Install $(basename "$apk") ($(date -r "$apk" '+%d %b %H:%M')) on the phone?" || { note "phone: skipped"; return; }
    if adb install -r "$apk" >/dev/null; then
        adb shell am force-stop "$PKG"
        adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
        ok "Installed and opened. On the phone: allow notification access and Bluetooth, choose this computer"
        note "phone: done"
    else
        warn "adb install failed"; note "phone: FAILED"
    fi
}

step_clipboard() {
    bold "4. Phone permissions (clipboard by itself, payment-app friendly)"
    phone_ready clipboard || { note "clipboard: no phone connected"; return; }
    adb shell pm path "$PKG" >/dev/null 2>&1 || { warn "Install the phone app first"; note "clipboard: app missing"; return; }
    ask "Grant the clipboard and Accessibility permissions over USB?" || { note "clipboard: skipped"; return; }
    local failed=0
    adb shell pm grant "$PKG" android.permission.READ_LOGS || failed=1
    adb shell appops set "$PKG" SYSTEM_ALERT_WINDOW allow || failed=1
    adb shell pm grant "$PKG" android.permission.WRITE_SECURE_SETTINGS || failed=1
    if [ "$failed" -eq 0 ]; then
        adb shell am force-stop "$PKG"
        adb shell monkey -p "$PKG" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
        ok "Granted. If the phone asks to allow log access, tap Allow"
        note "clipboard: done"
    else
        warn "Some grants failed (see above)"; note "clipboard: FAILED"
    fi
}

step_wifi() {
    bold "5. Fast transfers (Wi-Fi Direct helper)"
    ask "Install the Wi-Fi Direct helper? (sudo)" || { note "wifi: skipped"; return; }
    if sudo bash "$DIR/desktop/install-wifi-direct.sh"; then ok "Installed"; note "wifi: done"
    else warn "install-wifi-direct.sh failed"; note "wifi: FAILED"; fi
}

step_webcam() {
    bold "6. Phone as webcam"
    ask "Set up the PhoneLink virtual camera? (sudo, installs v4l2loopback)" || { note "webcam: skipped"; return; }
    if bash "$DIR/desktop/install-webcam.sh"; then ok "Virtual camera ready"; note "webcam: done"
    else warn "install-webcam.sh failed"; note "webcam: FAILED"; fi
}

step_login() {
    bold "7. Unlock at the login screen from the phone"
    echo "  Approve on the phone with your fingerprint or PIN, then click your name on the login screen."
    echo "  If the login screen ever misbehaves: Ctrl+Alt+F3, log in, sudo bash desktop/login/uninstall.sh"
    ask "Install the login-unlock service? (sudo; the login screen doesn't change yet)" || { note "login: skipped"; return; }
    sudo bash "$DIR/desktop/login/install.sh" || { warn "login/install.sh failed"; note "login: FAILED"; return; }
    ok "Service installed"
    if ask "Register this phone now? (opens a 2-minute window)"; then
        sudo /usr/local/sbin/phonelink-login enroll
        echo "  On the phone: PhoneLink › Unlock laptop › Set up, and confirm with your fingerprint or PIN."
        [ "$YES" -eq 1 ] || read -r -p "  Press Enter once the phone says Done… " _
    fi
    # Turning it on at the login screen changes GDM's password check: always ask, even with --yes.
    local reply
    read -r -p "  Turn it on at the login screen now? [y/N] " reply
    if [[ "$reply" =~ ^[Yy] ]]; then
        sudo bash "$DIR/desktop/login/install.sh" --pam && ok "On at the login screen" && note "login: on" && return
        warn "Couldn't turn it on"; note "login: service only (turning it on failed)"; return
    fi
    note "login: service installed, not on at the login screen yet (./setup.sh login)"
}

step_remote() {
    bold "8. Reach this computer over the internet"
    echo "  Stay connected when the phone is out of Bluetooth range."
    ask "Set up internet access through Cloudflare?" || { note "remote: skipped"; return; }
    /usr/bin/python3 -c 'import websockets, cryptography' 2>/dev/null || {
        command -v apt-get >/dev/null && get python3-websockets python3-cryptography; }
    /usr/bin/python3 -c 'import websockets, cryptography' 2>/dev/null || {
        warn "Needed first: python3-websockets python3-cryptography"; note "remote: FAILED"; return; }
    if ! grep -q '"relay"' "$HOME/.local/share/phone-notify/remote.json" 2>/dev/null; then
        # Ubuntu's own Node.js is too old for Cloudflare's tool, so it isn't installed from apt.
        node -e 'const [a, b] = process.versions.node.split("."); process.exit(a > 22 || (a == 22 && b >= 19) ? 0 : 1)' 2>/dev/null \
            && command -v npx >/dev/null || {
            warn "Needs Node.js 22.19 or newer (https://nodejs.org), then: npx wrangler login, and ./setup.sh remote"
            note "remote: needs Node.js 22.19+"; return; }
        bash "$DIR/cloudflare/deploy.sh" || {
            warn "Couldn't set up the relay. Log in with: npx wrangler login, then ./setup.sh remote"
            note "remote: FAILED"; return; }
    fi
    /usr/bin/python3 - "$DIR/desktop" <<'PY' || { note "remote: FAILED"; return; }
import sys
sys.path.insert(0, sys.argv[1])
from notification_policy import load_settings, save_settings
settings = load_settings()
settings["remote_access"] = True
save_settings(settings)
PY
    ok "On. Open PhoneLink on the phone near this computer once, so it gets its key"
    note "remote: on"
}

[ "$PICKED" -eq 0 ] && echo "PhoneLink setup: eight steps; each asks first. Run any step again later: ./setup.sh STEP"
for s in "${STEPS[@]}"; do "step_$s"; done

bold "Summary"
for r in "${RESULTS[@]}"; do echo "  $r"; done
echo
echo "Everything else (permissions, features) is in PhoneLink › Setup guide on both devices."

#!/usr/bin/env bash
# PhoneLink: set up everything, step by step.
#
#   ./setup.sh            asks before each step
#   ./setup.sh --yes      every step, no questions (sudo still asks for your password)
#   ./setup.sh STEP...    only those steps: app phone clipboard wifi webcam login remote
#
# Steps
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
# Every step can run again safely. The same steps are buttons in PhoneLink ›
# Settings › Setup guide (computer) and Setup guide (phone).
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG=com.notifybridge
YES=0
STEPS=()
for arg in "$@"; do
    case "$arg" in
        -y|--yes) YES=1 ;;
        -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
        app|phone|clipboard|wifi|webcam|login|remote) STEPS+=("$arg") ;;
        *) echo "Unknown step: $arg (see ./setup.sh --help)" >&2; exit 2 ;;
    esac
done
if [ ${#STEPS[@]} -eq 0 ]; then
    STEPS=(app phone clipboard wifi webcam login remote)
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
phone_ready() {
    command -v adb >/dev/null || { warn "adb isn't installed (sudo apt install adb)"; return 1; }
    if ! adb get-state >/dev/null 2>&1; then
        warn "No phone over USB. Plug it in with USB debugging on (Developer options), allow this computer, then run: ./setup.sh ${1:-phone}"
        return 1
    fi
}
RESULTS=()
note() { RESULTS+=("$1"); }

step_app() {
    bold "1. PhoneLink on this computer"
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
    bold "2. PhoneLink on the phone"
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
    bold "3. Phone permissions (clipboard by itself, payment-app friendly)"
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
    bold "4. Fast transfers (Wi-Fi Direct helper)"
    ask "Install the Wi-Fi Direct helper? (sudo)" || { note "wifi: skipped"; return; }
    if sudo bash "$DIR/desktop/install-wifi-direct.sh"; then ok "Installed"; note "wifi: done"
    else warn "install-wifi-direct.sh failed"; note "wifi: FAILED"; fi
}

step_webcam() {
    bold "5. Phone as webcam"
    ask "Set up the PhoneLink virtual camera? (sudo, installs v4l2loopback)" || { note "webcam: skipped"; return; }
    if bash "$DIR/desktop/install-webcam.sh"; then ok "Virtual camera ready"; note "webcam: done"
    else warn "install-webcam.sh failed"; note "webcam: FAILED"; fi
}

step_login() {
    bold "6. Unlock at the login screen from the phone"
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
    bold "7. Reach this computer over the internet"
    echo "  Stay connected when the phone is out of Bluetooth range."
    ask "Set up internet access through Cloudflare?" || { note "remote: skipped"; return; }
    /usr/bin/python3 -c 'import websockets, cryptography' 2>/dev/null || {
        warn "Needed first: sudo apt install python3-websockets python3-cryptography"; note "remote: FAILED"; return; }
    if ! grep -q '"relay"' "$HOME/.local/share/phone-notify/remote.json" 2>/dev/null; then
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

[ "$PICKED" -eq 0 ] && echo "PhoneLink setup: seven steps; each asks first. Run any step again later: ./setup.sh STEP"
for s in "${STEPS[@]}"; do "step_$s"; done

bold "Summary"
for r in "${RESULTS[@]}"; do echo "  $r"; done
echo
echo "Everything else (permissions, features) is in PhoneLink › Setup guide on both devices."

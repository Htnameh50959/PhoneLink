#!/usr/bin/env bash
# Builds phonelink_VERSION_all.deb (Ubuntu 24.04, Mint 22, Debian 13 and newer). No sudo needed.
#   packaging/build-deb.sh [OUTPUT_FOLDER]      default: dist/
# VERSION is the Windows app's (windows/Directory.Build.props): both are released together.
set -euo pipefail
umask 022
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(dirname "$HERE")"
VERSION="$(sed -n 's|.*<Version>\(.*\)</Version>.*|\1|p' "$SRC/windows/Directory.Build.props")"
[[ "$VERSION" =~ ^[0-9.]+$ ]] || { echo "No version found" >&2; exit 1; }
OUT="${1:-$SRC/dist}"; mkdir -p "$OUT"
ROOT="$(mktemp -d)"; trap 'rm -rf "$ROOT"' EXIT
chmod 755 "$ROOT"
UUID=phone-link@hemanth
LIB="$ROOT/usr/share/phonelink"
EXT="$ROOT/usr/share/gnome-shell/extensions/$UUID"
ICON=com.notifybridge.PhoneNotify

# Same layout as the project folder: setup.sh and the app find their parts next to them.
install -D -m 644 -t "$LIB/desktop" "$SRC"/desktop/*.py
install -D -m 644 -t "$LIB/desktop/modules" "$SRC"/desktop/modules/*.py
install -D -m 644 -t "$LIB/desktop/data" "$SRC/desktop/data/$ICON.svg"
install -m 755 "$SRC"/desktop/install-{webcam,wifi-direct,dualboot,update}.sh "$LIB/desktop/"
# Only to take away the login-screen unlock that versions up to 1.3 could set up.
install -D -m 755 -t "$LIB/desktop/login" "$SRC/desktop/login/uninstall.sh"
install -D -m 644 -t "$LIB/cloudflare/relay-worker" "$SRC"/cloudflare/relay-worker/{worker.js,wrangler.toml}
install -m 755 "$SRC/cloudflare/deploy.sh" "$LIB/cloudflare/"
install -m 755 "$SRC/setup.sh" "$HERE/receiver-on.sh" "$HERE/extension-on.py" "$LIB/"
install -m 644 "$SRC/NotifyBridge.apk" "$HERE/60-phonelink-uinput.rules" "$LIB/"
echo "$VERSION" >"$LIB/VERSION"
install -D -m 644 "$SRC/desktop/data/$ICON.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/$ICON.svg"
install -D -m 644 -t "$ROOT/usr/share/doc/phonelink" "$SRC/README.md"
install -m 644 "$SRC/LICENSE" "$ROOT/usr/share/doc/phonelink/copyright"

install -D -m 644 -t "$EXT" "$SRC"/desktop/gnome-extension/{metadata.json,extension.js,prefs.js,shortcuts.js,action.py,stylesheet.css} \
    "$SRC/desktop/notification_policy.py"
install -D -m 644 -t "$EXT/schemas" "$SRC"/desktop/gnome-extension/schemas/*.gschema.xml
glib-compile-schemas --strict "$EXT/schemas"

# What differs from running in the project folder. Stops the build if one of these texts changes.
python3 -I - "$LIB" "$EXT" <<'PY'
import pathlib, sys
lib, ext = map(pathlib.Path, sys.argv[1:])
AT = "/usr/share/phonelink/desktop"
def change(path, *pairs):
    text = path.read_text()
    for old, new in pairs:
        assert old in text, f"{path.name}: {old!r} not found"
        text = text.replace(old, new)
    path.write_text(text)

change(ext / "action.py", ('os.path.expanduser("~/.local/share/applications/com.notifybridge.PhoneNotify.desktop")',
                           '"/usr/share/applications/com.notifybridge.PhoneNotify.desktop"'))
change(lib / "desktop/setup_guide.py",
       ("Easiest: in the PhoneLink folder run ./setup.sh. It does every step below for the computer and ",
        "Easiest: run phonelink-setup in a terminal. It does the steps below for the computer and "),
       ("On the computer, run desktop/install.sh from the PhoneLink folder. It adds PhoneLink to the ",
        "On the computer PhoneLink is installed already: it's in the "),
       ("app menu and starts the receiver at every login (no sudo).", "app menu, and its receiver starts at every login."),
       ("sudo desktop/install-wifi-direct.sh", f"sudo {AT}/install-wifi-direct.sh"),
       ("./setup.sh remote", "phonelink-setup remote"))
change(lib / "desktop/switch_system.py", ("sudo desktop/install-dualboot.sh", f"sudo {AT}/install-dualboot.sh"))
change(lib / "desktop/remote_access.py", ("./setup.sh remote", "phonelink-setup remote"))
change(lib / "desktop/remote.py", ("run ./setup.sh control in the PhoneLink folder on the computer.",
                                   "install PhoneLink's .deb package again on the computer, then restart it."))
change(lib / "desktop/plain_session.py", ("run ./setup.sh control in the PhoneLink folder,", "install its .deb package again,"))
change(lib / "desktop/modules/collab.py", ("run ./setup.sh control in the PhoneLink folder",
                                           "install PhoneLink's .deb package again and restart the computer"))
change(lib / "desktop/fastlink.py", ("sudo desktop/install-wifi-direct.sh", f"sudo {AT}/install-wifi-direct.sh"))
change(lib / "desktop/modules/system.py", ("./setup.sh remote in the PhoneLink folder", "phonelink-setup remote in a terminal"))
change(lib / "setup.sh",
       ("./setup.sh", "phonelink-setup"),
       # The package did these three; "app" would make a copy in the home folder that hides the package's.
       ("STEPS=(deps app control phone", "STEPS=(phone"),
       ("deps|app|control|phone|", "phone|"),
       ("only those steps: deps app control phone", "only those steps: phone"),
       ("#   deps       the packages PhoneLink needs, only the missing ones (sudo; apt: Ubuntu, Mint, Debian)\n", ""),
       ("#   app        the computer side: receiver, PhoneLink in the app menu, top-bar menu (no sudo)\n", ""),
       ("#   control    touchpad and keyboard from the phone on GleamOS and others without GNOME (sudo)\n", ""),
       ("All but deps and control are also buttons", "They are also buttons"),
       ("sed -n '2,21p'", "sed -n '2,18p'"),
       ("PhoneLink setup: eight steps", "PhoneLink setup: five steps"),
       *((f'bold "{n}. ', f'bold "{n - 3}. ') for n in range(4, 9)))
# wrangler writes next to its project, which only root can do here
change(lib / "cloudflare/deploy.sh",
       ('cd "$DIR/relay-worker"\n',
        'WORK="$(mktemp -d)"; trap \'rm -rf "$WORK"\' EXIT\ncp "$DIR"/relay-worker/* "$WORK/"\ncd "$WORK"\n'))
PY

# Restarting in Windows from the phone: the one step that needs root
install -d "$ROOT/usr/lib/systemd/system"
sed 's|@DIR@|/usr/share/phonelink/desktop|' "$HERE/phonelink-switch@.service" >"$ROOT/usr/lib/systemd/system/phonelink-switch@.service"
chmod 644 "$ROOT/usr/lib/systemd/system/phonelink-switch@.service"
install -D -m 644 -t "$ROOT/usr/share/polkit-1/rules.d" "$HERE/60-phonelink-switch.rules"

mkdir -p "$ROOT/usr/bin" "$ROOT/usr/share/applications" "$ROOT/etc/xdg/autostart" "$ROOT/usr/lib/systemd/user" "$ROOT/DEBIAN"
cat >"$ROOT/usr/bin/phonelink" <<EOF
#!/bin/sh
/usr/share/phonelink/receiver-on.sh >/dev/null 2>&1 || true
/usr/share/phonelink/extension-on.py $UUID phonelink || true
exec /usr/bin/python3 /usr/share/phonelink/desktop/phone_notify_app.py "\$@"
EOF
printf '#!/bin/sh\nexec bash /usr/share/phonelink/setup.sh "$@"\n' >"$ROOT/usr/bin/phonelink-setup"
chmod 755 "$ROOT/usr/bin/"*
sed 's|^Exec=.*|Exec=/usr/bin/phonelink|' "$SRC/desktop/data/$ICON.desktop" >"$ROOT/usr/share/applications/$ICON.desktop"
sed 's|@DIR@|/usr/share/phonelink/desktop|' "$SRC/desktop/data/phone-notify.service" >"$ROOT/usr/lib/systemd/user/phone-notify.service"
for what in receiver extension; do
    case $what in
        receiver) name=phonelink exec=/usr/share/phonelink/receiver-on.sh only= ;;
        extension) name=phonelink-extension exec="/usr/share/phonelink/extension-on.py $UUID phonelink" only="OnlyShowIn=GNOME;"$'\n' ;;
    esac
    cat >"$ROOT/etc/xdg/autostart/$name.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=PhoneLink $what
Comment=Turns PhoneLink's $what on
Exec=$exec
TryExec=${exec%% *}
${only}NoDisplay=true
EOF
    echo "/etc/xdg/autostart/$name.desktop" >>"$ROOT/DEBIAN/conffiles"
done

cat >"$ROOT/DEBIAN/control" <<EOF
Package: phonelink
Version: $VERSION
Architecture: all
Maintainer: Htnameh50959 <Htnameh50959@users.noreply.github.com>
Installed-Size: $(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)
Section: utils
Priority: optional
Homepage: https://github.com/Htnameh50959/PhoneLink
Depends: python3, python3-gi, python3-gi-cairo, python3-dbus, python3-qrcode, python3-cryptography, python3-websockets, bluez, libnotify-bin, gir1.2-gtk-3.0, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-secret-1, libglib2.0-bin, xdg-utils, wl-clipboard | xclip, gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-libav, gstreamer1.0-pipewire, python3-evdev, libxkbcommon0
Recommends: efibootmgr, gstreamer1.0-tools, gstreamer1.0-plugins-ugly, adb, network-manager, avahi-daemon, avahi-utils, dnsmasq-base, iw, iproute2, wl-clipboard, xclip, playerctl, pulseaudio-utils, zenity, pkexec, gnome-keyring | kwalletmanager
Suggests: gnome-shell, v4l2loopback-dkms, python3-hivex
Description: Android phone's notifications, files and clipboard on this computer
 Connects an Android phone over Bluetooth and Wi-Fi: notifications, calls,
 clipboard, files, phone screen, camera and remote control.
 .
 The phone app (NotifyBridge.apk) is included: phonelink-setup installs it on
 a phone connected over USB. In GNOME there is also a top-bar menu.
EOF
cat >"$ROOT/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
[ "$1" = configure ] || exit 0
py3compile -p phonelink /usr/share/phonelink || true
# Touchpad and keyboard from the phone go through /dev/uinput where GNOME's own way is missing.
# A computer with only GNOME doesn't need that access, so it doesn't get it.
RULE=/etc/udev/rules.d/60-phonelink-uinput.rules
if ! command -v gnome-shell >/dev/null 2>&1 || command -v cutefish-compositor >/dev/null 2>&1; then
    mkdir -p /etc/udev/rules.d /etc/modules-load.d
    cp /usr/share/phonelink/60-phonelink-uinput.rules "$RULE"
    echo uinput >/etc/modules-load.d/phonelink-uinput.conf
    modprobe uinput 2>/dev/null || true
    if [ -d /run/udev ]; then
        udevadm control --reload 2>/dev/null || true
        udevadm trigger --settle --subsystem-match=misc --sysname-match=uinput 2>/dev/null || true
    fi
else
    rm -f "$RULE" /etc/modules-load.d/phonelink-uinput.conf
fi
[ ! -d /run/systemd/system ] || systemctl daemon-reload || true
# An update: receivers that are running take the new version
if [ -n "$2" ] && [ -d /run/systemd/system ]; then
    for uid in $(loginctl list-users --no-legend 2>/dev/null | awk '{print $1}'); do
        systemctl --user -M "$uid@.host" daemon-reload 2>/dev/null || true
        systemctl --user -M "$uid@.host" try-restart phone-notify.service 2>/dev/null || true
    done
fi
EOF
cat >"$ROOT/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
APP=/usr/share/phonelink/desktop
if [ "$1" = remove ]; then
    if [ -d /run/systemd/system ]; then
        for uid in $(loginctl list-users --no-legend 2>/dev/null | awk '{print $1}'); do
            # Only this package's receiver, not one installed from the project folder
            case "$(systemctl --user -M "$uid@.host" show -p FragmentPath phone-notify.service 2>/dev/null)" in
                */usr/lib/systemd/user/*) systemctl --user -M "$uid@.host" stop phone-notify.service 2>/dev/null || true ;;
            esac
        done
    fi
    # The parts turned on from Settings › Setup guide, which put files outside the package.
    # The login screen first: it must not keep a rule for a program that is gone.
    if [ -e /etc/systemd/system/phonelink-login.service ] || [ -d /usr/local/lib/phonelink-login ]; then
        bash $APP/login/uninstall.sh || true
    fi
    [ ! -e /etc/systemd/system/phonelink-dualboot.service ] || bash $APP/install-dualboot.sh --remove || true
    if [ -e /etc/systemd/system/notifybridge-p2p.service ]; then
        systemctl disable --now notifybridge-p2p.service 2>/dev/null || true
        rm -f /etc/systemd/system/notifybridge-p2p.service
        rm -rf /usr/local/lib/notifybridge
        systemctl daemon-reload 2>/dev/null || true
    fi
    rm -f /etc/modprobe.d/phonelink-webcam.conf /etc/modules-load.d/phonelink-webcam.conf
    if [ -e /etc/udev/rules.d/60-phonelink-uinput.rules ]; then
        rm -f /etc/udev/rules.d/60-phonelink-uinput.rules /etc/modules-load.d/phonelink-uinput.conf
        udevadm control --reload 2>/dev/null || true
        udevadm trigger --subsystem-match=misc --sysname-match=uinput 2>/dev/null || true
    fi
fi
py3clean -p phonelink 2>/dev/null || true
find /usr/share/phonelink /usr/share/gnome-shell/extensions/phone-link@hemanth -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
EOF
chmod 755 "$ROOT/DEBIAN/"{postinst,prerm}
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$OUT/phonelink_${VERSION}_all.deb"

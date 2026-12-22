#!/usr/bin/python3 -I
"""
PhoneLink login unlock: the paired phone unlocks this computer at the login
screen (GDM) and at the lock screen, after its owner's fingerprint or PIN.

Runs as root (systemd: phonelink-login.service), installed by install.sh into
/usr/local/lib/phonelink-login/. Self-contained on purpose: it never imports
from the project folder, which the user can write.

  Bluetooth  its own RFCOMM service (LOGIN_UUID, channel 23), only for bonded
             phones listed in config.json. One JSON object per line:
               computer → phone  login_hello      host, user, state, enrolled, enrolling
               phone → computer  login_enroll     pubkey (P-256, DER, base64): only while
                                                  `phonelink-login enroll` has a window open
               phone → computer  login_start      → login_challenge  nonce, user, host
               phone → computer  login_approve    sig: ECDSA-SHA256 over challenge_text()
               computer → phone  login_ok / login_error
             The phone's key lives in its Android Keystore and signs only after
             the fingerprint / PIN, so the approval proves the owner was there.
  Approval   /run/phonelink-login/approval.json (root 0600): user + expiry
             (APPROVAL_S). pam_check.py (pam_exec in /etc/pam.d/gdm-password)
             accepts it once. If the user's session is merely locked, this
             daemon unlocks it through logind straight away.

  phonelink-login.py serve     the daemon
  phonelink-login.py enroll    open a 2-minute window for the phone to register its key
"""
import base64
import datetime
import json
import os
import secrets
import socket
import sys
import threading
import time

LOGIN_UUID = "8f3d6a2e-4c1b-4b7e-9a51-2f6c0d9e7b14"   # BluetoothSender.SERVICE_UUID + 1
CHANNEL = 23                                          # the user's receiver uses 22
PROFILE_PATH = "/org/phonelink/login"
CONFIG_DIR = "/etc/phonelink-login"
RUN_DIR = "/run/phonelink-login"
APPROVAL_S = 60        # click your name within this long after approving on the phone
CHALLENGE_S = 90       # the phone has this long to sign a challenge
ENROLL_S = 120
MAX_LINE = 8192


def log(message):
    print(f"[{datetime.datetime.now():%H:%M:%S}] {message}", flush=True)


# ------------------------------------------------------------------ files --
def config_path(base=CONFIG_DIR):
    return os.path.join(base, "config.json")


def load_config(base=CONFIG_DIR):
    try:
        with open(config_path(base), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"user": None, "phones": {}}
    if not isinstance(data, dict):
        return {"user": None, "phones": {}}
    phones = data.get("phones") if isinstance(data.get("phones"), dict) else {}
    return {"user": data.get("user"), "phones": {k.upper(): (v if isinstance(v, dict) else {})
                                                for k, v in phones.items()}}


def write_private(path, data):
    """Write JSON readable by root only, atomically."""
    tmp = f"{path}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def save_config(config, base=CONFIG_DIR):
    write_private(config_path(base), config)


def enroll_open(run_dir=RUN_DIR, now=None):
    try:
        with open(os.path.join(run_dir, "enroll"), encoding="utf-8") as f:
            return float(f.read().strip() or 0) > (now or time.time())
    except (OSError, ValueError):
        return False


def open_enroll_window(run_dir=RUN_DIR):
    os.makedirs(run_dir, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(run_dir, "enroll"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(str(time.time() + ENROLL_S))


def close_enroll_window(run_dir=RUN_DIR):
    try:
        os.unlink(os.path.join(run_dir, "enroll"))
    except OSError:
        pass


def write_approval(user, run_dir=RUN_DIR, now=None):
    os.makedirs(run_dir, mode=0o700, exist_ok=True)
    write_private(os.path.join(run_dir, "approval.json"),
                  {"user": user, "expires": (now or time.time()) + APPROVAL_S})


# ----------------------------------------------------------------- crypto --
def challenge_text(host, user, nonce):
    return f"phonelink-login/1\n{host}\n{user}\n{nonce}".encode("utf-8")


def load_public_key(encoded):
    """A P-256 public key from the phone (X.509 SubjectPublicKeyInfo, DER, base64)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_der_public_key
    key = load_der_public_key(base64.b64decode(encoded, validate=True))
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise ValueError("not a P-256 key")
    return key


def signature_ok(encoded_key, message, encoded_sig):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        key = load_public_key(encoded_key)
        key.verify(base64.b64decode(encoded_sig, validate=True), message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


# ----------------------------------------------------------------- logind --
def _logind():
    import dbus
    bus = dbus.SystemBus()
    return dbus, bus, dbus.Interface(bus.get_object("org.freedesktop.login1", "/org/freedesktop/login1"),
                                     "org.freedesktop.login1.Manager")


def user_sessions(user):
    """[(object path, locked)] for the user's graphical sessions."""
    import pwd
    try:
        uid = pwd.getpwnam(user).pw_uid
    except KeyError:
        return []
    dbus, bus, manager = _logind()
    found = []
    for _sid, s_uid, _name, _seat, path in manager.ListSessions():
        if int(s_uid) != uid:
            continue
        props = dbus.Interface(bus.get_object("org.freedesktop.login1", path), "org.freedesktop.DBus.Properties")
        if str(props.Get("org.freedesktop.login1.Session", "Type")) not in ("wayland", "x11"):
            continue
        if str(props.Get("org.freedesktop.login1.Session", "Class")) != "user":
            continue
        found.append((path, bool(props.Get("org.freedesktop.login1.Session", "LockedHint"))))
    return found


def computer_state(user):
    try:
        sessions = user_sessions(user)
    except Exception:  # noqa: BLE001 - logind unavailable: say nothing useful
        return "unknown"
    if not sessions:
        return "login_screen"
    return "locked" if all(locked for _p, locked in sessions) else "active"


def unlock_sessions(user):
    dbus, bus, _manager = _logind()
    done = False
    for path, locked in user_sessions(user):
        if locked:
            dbus.Interface(bus.get_object("org.freedesktop.login1", path),
                           "org.freedesktop.login1.Session").Unlock()
            done = True
    return done


# ------------------------------------------------------------ connection --
class Conversation:
    """One phone connection: hello, then enroll or challenge → approve."""

    def __init__(self, address, config, send, host=None, now=time.time, run_dir=RUN_DIR,
                 config_dir=CONFIG_DIR, state=computer_state, unlock=unlock_sessions):
        self.address = address.upper()
        self.config = config
        self.send = send
        self.host = host or socket.gethostname()
        self.now = now
        self.run_dir = run_dir
        self.config_dir = config_dir
        self.state = state
        self.unlock = unlock
        self.nonce = None
        self.nonce_at = 0

    @property
    def user(self):
        return self.config.get("user")

    def phone(self):
        return self.config["phones"].get(self.address)

    def hello(self):
        phone = self.phone() or {}
        self.send({"type": "login_hello", "host": self.host, "user": self.user,
                   "state": self.state(self.user), "enrolled": bool(phone.get("pubkey")),
                   "enrolling": enroll_open(self.run_dir)})

    def handle(self, msg):
        t = msg.get("type")
        phone = self.phone()
        if phone is None or not self.user:
            self.send({"type": "login_error", "error": "This phone isn't set up for login unlock"})
            return
        if t == "login_enroll":
            if not enroll_open(self.run_dir):
                self.send({"type": "login_error", "error": "Run 'sudo phonelink-login enroll' on the computer first"})
                return
            try:
                load_public_key(str(msg.get("pubkey") or ""))
            except Exception:  # noqa: BLE001 - any parse failure is a bad key
                self.send({"type": "login_error", "error": "The phone sent an unusable key"})
                return
            phone["pubkey"] = msg["pubkey"]
            phone["enrolled"] = datetime.datetime.now().isoformat(timespec="seconds")
            if msg.get("phone"):
                phone["name"] = str(msg["phone"])[:80]
            save_config(self.config, self.config_dir)
            close_enroll_window(self.run_dir)
            log(f"Enrolled {phone.get('name') or self.address} for login unlock")
            self.send({"type": "login_enrolled", "host": self.host, "user": self.user})
        elif t == "login_start":
            if not phone.get("pubkey"):
                self.send({"type": "login_error", "error": "Set up login unlock first"})
                return
            self.nonce = secrets.token_hex(16)
            self.nonce_at = self.now()
            self.send({"type": "login_challenge", "nonce": self.nonce, "user": self.user, "host": self.host})
        elif t == "login_approve":
            nonce, self.nonce = self.nonce, None    # single use
            if not nonce or self.now() - self.nonce_at > CHALLENGE_S:
                self.send({"type": "login_error", "error": "That request expired. Try again"})
                return
            if not signature_ok(phone.get("pubkey"), challenge_text(self.host, self.user, nonce),
                                str(msg.get("sig") or "")):
                log(f"Rejected a login approval from {self.address}: bad signature")
                self.send({"type": "login_error", "error": "The computer couldn't verify this phone"})
                return
            unlocked = False
            try:
                unlocked = self.unlock(self.user)
            except Exception as error:  # noqa: BLE001 - the login-screen path still works
                log(f"Couldn't unlock the session: {error}")
            if not unlocked:
                # at the login screen: GDM's password check (pam_check.py) takes this once
                write_approval(self.user, self.run_dir, self.now())
            log(f"Login approved by {phone.get('name') or self.address}"
                + (" (unlocked the session)" if unlocked else ""))
            self.send({"type": "login_ok", "unlocked": unlocked, "expires_s": APPROVAL_S,
                       "state": self.state(self.user)})


def serve_connection(sock, address):
    config = load_config()
    if address.upper() not in config["phones"]:
        log(f"Ignoring {address}: not set up for login unlock")
        sock.close()
        return
    sock.settimeout(CHALLENGE_S + 30)

    def send(obj):
        sock.sendall((json.dumps(obj) + "\n").encode("utf-8"))

    convo = Conversation(address, config, send)
    try:
        convo.hello()
        buf = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
            if len(buf) > MAX_LINE and b"\n" not in buf:
                break
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    convo.handle(msg)
    except OSError:
        pass
    finally:
        sock.close()


def serve():
    import dbus
    import dbus.mainloop.glib
    import dbus.service
    from gi.repository import GLib

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()

    class Profile(dbus.service.Object):
        @dbus.service.method("org.bluez.Profile1", in_signature="", out_signature="")
        def Release(self):
            pass

        @dbus.service.method("org.bluez.Profile1", in_signature="o", out_signature="")
        def RequestDisconnection(self, device):
            pass

        @dbus.service.method("org.bluez.Profile1", in_signature="oha{sv}", out_signature="")
        def NewConnection(self, device, fd, properties):
            try:
                address = str(dbus.Interface(bus.get_object("org.bluez", device), "org.freedesktop.DBus.Properties")
                              .Get("org.bluez.Device1", "Address"))
            except dbus.DBusException:
                os.close(fd.take())
                return
            raw = fd.take()
            os.set_blocking(raw, True)
            sock = socket.socket(fileno=raw)
            threading.Thread(target=serve_connection, args=(sock, address), daemon=True).start()

    profile = Profile(bus, PROFILE_PATH)

    def register():
        try:
            manager = dbus.Interface(bus.get_object("org.bluez", "/org/bluez"), "org.bluez.ProfileManager1")
            manager.RegisterProfile(PROFILE_PATH, LOGIN_UUID, {
                "Name": "PhoneLink login unlock", "Role": "server",
                "Channel": dbus.UInt16(CHANNEL),
                "RequireAuthentication": dbus.Boolean(True),   # bonded, encrypted link only
                "RequireAuthorization": dbus.Boolean(False),
            })
            log(f"Waiting for the phone on RFCOMM channel {CHANNEL}")
            return False
        except dbus.DBusException as error:
            log(f"BlueZ not ready ({error.get_dbus_message()}); retrying")
            return True

    if register():
        GLib.timeout_add_seconds(5, register)
    def bluez_changed(_name, _old, new):
        if new:   # bluetoothd restarted: register again
            GLib.timeout_add_seconds(1, register)

    bus.add_signal_receiver(bluez_changed, signal_name="NameOwnerChanged",
                            dbus_interface="org.freedesktop.DBus", arg0="org.bluez")
    _ = profile   # keep the exported object alive
    GLib.MainLoop().run()


def main(argv):
    if os.geteuid() != 0:
        print("phonelink-login must run as root", file=sys.stderr)
        return 1
    command = argv[1] if len(argv) > 1 else "serve"
    if command == "serve":
        os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
        serve()
        return 0
    if command == "enroll":
        open_enroll_window()
        print(f"For the next {ENROLL_S // 60} minutes: on the phone, open PhoneLink › Unlock laptop "
              "(Quick Settings tile) and confirm with your fingerprint or PIN.")
        return 0
    print("usage: phonelink-login [serve|enroll]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

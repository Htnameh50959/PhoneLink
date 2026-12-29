"""PhoneLink session layer: pairing codes, challenge/response and the reconnect ledger.

Bluetooth already authenticates the *link* (both devices are bonded), but it says
nothing about the PhoneLink app on the other end, it gives no replay protection
inside the stream, and it cannot tell this computer whether the phone knows the
same pairing secret. This module adds that missing layer:

* a pairing code that carries a 256-bit secret from the computer to the phone
  (``BTPAIR2|address|name|secret``), so the first pairing provisions a key;
* an HMAC-SHA256 challenge/response over the existing RFCOMM stream, with a
  fresh nonce per connection, a replay set and a bounded number of attempts;
* a ledger of connects, drops, rejected devices and failed handshakes so the UI
  can show whether reconnection actually works instead of guessing.

Only the standard library is used: the receiver, the desktop UI and the tests all
import this module, and the CI test job installs nothing but pytest.

Protocol (newline-delimited JSON inside the existing Bluetooth stream):

    pc   -> phone  {"type": "auth_challenge", "v": 1, "nonce": "<32 hex>"}
    phone-> pc     {"type": "auth_response", "v": 1, "nonce": "<same>",
                    "mac": HMAC(secret, "phonelink-auth-v1|<nonce>|<ADDRESS>")}
    pc   -> phone  {"type": "auth_ok", "v": 1,
                    "mac": HMAC(secret, "phonelink-auth-v1-pc|<nonce>")}
    pc   -> phone  {"type": "auth_failed", "reason": "..."}       then close

ADDRESS is the computer's, as the phone read it from the code.

trusted.json holds two kinds of record. One with ``pending`` is a code waiting for
a phone; it is filed under the *computer's* address, because nobody knows yet which
phone will scan it. The phone that proves its key gets a record of its own, under the
*phone's* address, and the code is gone: see :func:`admit` and :func:`proved`.

A phone paired with an older code has no secret stored on either side; that
session stays on address trust and the UI reports it as such.
"""

import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

PROTOCOL_VERSION = 2
CODE_V1 = "BTPAIR"
CODE_V2 = "BTPAIR2"
DEFAULT_TTL = 15 * 60
MAX_EVENTS = 200
MAX_ATTEMPTS = 3

_ADDRESS = re.compile(r"^[0-9A-F]{2}(?::[0-9A-F]{2}){5}$")
_SECRET = re.compile(r"^[0-9a-f]{64}$")

EVENTS = ("connected", "disconnected", "auth_ok", "auth_failed", "rejected",
          "reconnect_requested")

# Capabilities a phone may report in its hello. Anything else is shown verbatim,
# because a newer app may know features this build does not.
KNOWN_CAPABILITIES = (
    "notifications", "clipboard_text", "clipboard_image", "files", "ring",
    "media", "links", "screen", "remote", "calls", "status", "auth",
)


# ------------------------------------------------------------------ helpers --
def iso_now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def valid_address(value):
    return bool(_ADDRESS.match(str(value or "").strip().upper()))


def new_secret():
    """A fresh 256-bit pairing secret, hex encoded."""
    return secrets.token_hex(32)


def new_nonce():
    return secrets.token_hex(16)


def _clean(text, fallback=""):
    return " ".join(str(text or "").replace("|", " ").split()) or fallback


def _key(secret):
    try:
        key = bytes.fromhex(str(secret or ""))
    except (TypeError, ValueError):
        raise ValueError("pairing secret must be 64 hexadecimal characters") from None
    if len(key) != 32:
        raise ValueError("pairing secret must be 32 bytes")
    return key


# -------------------------------------------------------------- pairing code --
class PairingCode:
    """The code this computer shows for one phone to scan once."""

    def __init__(self, address, name="PhoneLink-PC", secret=None, ttl=DEFAULT_TTL):
        if not valid_address(address):
            raise ValueError("a Bluetooth address like AA:BB:CC:DD:EE:FF is required")
        self.address = str(address).strip().upper()
        self.name = _clean(name, "PhoneLink-PC")
        self.secret = secret or new_secret()
        _key(self.secret)  # fail early on a truncated secret
        self.issued = time.time()
        self.ttl = int(ttl)
        self.expires = self.issued + self.ttl if self.ttl else 0

    def payload(self):
        """``BTPAIR2|<address>|<name>|<secret>`` — the QR contents.

        No expiry in it: the phone would compare that with its own clock and refuse a
        new code when the two clocks differ. This computer stops accepting it by itself."""
        return f"{CODE_V2}|{self.address}|{self.name}|{self.secret}"

    def seconds_left(self):
        if not self.expires:
            return None
        return max(0, int(self.expires - time.time()))

    def expired(self):
        left = self.seconds_left()
        return left is not None and left <= 0

    def entry(self, added=None):
        """The record to store in trusted.json while the phone has not answered yet."""
        record = {
            "name": self.name,
            "added": added or iso_now(),
            "secret": self.secret,
            "pending": True,
        }
        if self.expires:
            record["expires"] = datetime.datetime.fromtimestamp(self.expires).isoformat(timespec="seconds")
        return record


def parse_code(text):
    """Parse a scanned/typed pairing code. Returns None when it is not one.

    Version 1 codes (``BTPAIR|address|name``) are still accepted: they provision
    address trust without a session key, which the UI labels as legacy.
    """
    raw = str(text or "").strip()
    parts = raw.split("|")
    if len(parts) < 2 or parts[0] not in (CODE_V1, CODE_V2):
        return None
    address = parts[1].strip().upper()
    if not valid_address(address):
        return None
    name = _clean(parts[2] if len(parts) > 2 else "", address)
    result = {"version": 1, "address": address, "name": name, "secret": None,
              "expires": None, "expired": False, "raw": raw, "error": None}
    if parts[0] != CODE_V2:
        return result
    result["version"] = 2
    secret = parts[3].strip().lower() if len(parts) > 3 else ""
    if not _SECRET.match(secret):
        result["error"] = "This pairing code has no valid session key"
        return result
    result["secret"] = secret
    if len(parts) > 4:
        try:
            result["expires"] = float(parts[4].strip())
        except ValueError:
            result["error"] = "This pairing code has a broken expiry"
            return result
    if result["expires"] is not None and time.time() > result["expires"]:
        result["expired"] = True
    return result


def entry_from_code(code):
    """trusted.json record for a parsed code (see :func:`parse_code`)."""
    if not code or code.get("error"):
        raise ValueError((code or {}).get("error") or "Not a pairing code")
    if code.get("expired"):
        raise ValueError("That pairing code has expired")
    record = {"name": code["name"], "added": iso_now()}
    if code.get("secret"):
        record["secret"] = code["secret"]
        record["pending"] = True
    if code.get("expires"):
        record["expires"] = datetime.datetime.fromtimestamp(code["expires"]).isoformat(timespec="seconds")
    return record


def trust_mode(entry):
    """``session`` when a key was provisioned, ``address`` for legacy pairings."""
    if not isinstance(entry, dict):
        return "unknown"
    return "session" if entry.get("secret") else "address"


def entry_problem(entry, now=None):
    """Why a trusted entry cannot be used right now, or "" when it can."""
    if not isinstance(entry, dict):
        return "no pairing record"
    expires = entry.get("expires")
    if entry.get("pending") and expires:
        try:
            moment = datetime.datetime.fromisoformat(str(expires))
        except (TypeError, ValueError):
            return ""
        if datetime.datetime.now() > moment:
            return "the pairing code expired"
    return ""


# --------------------------------------------------------- who may connect ----
def is_code(entry):
    """A code waiting for a phone, not a phone."""
    return isinstance(entry, dict) and bool(entry.get("pending"))


def phones_only(records):
    return {address: entry for address, entry in records.items() if not is_code(entry)}


def _find(records, address):
    wanted = str(address or "").upper()
    return next((entry for key, entry in records.items()
                 if wanted and key.upper() == wanted and not is_code(entry)), None)


def admit(records, address, never_paired=True):
    """May the phone at this address connect? (answer, keys, reason)

    ``pin``      nothing was ever paired here: trust this first phone by its address. Not after
                 the last phone was removed, or that phone would be back within seconds
    ``address``  known from before keys existed. A waiting code doesn't change that: such
                 a phone has no key to show, and asking for one would shut it out
    ``key``      it must prove one of ``keys``: [(secret, computer address), ...]
    ``no``       refused, because of ``reason``
    """
    if not records and never_paired:
        return "pin", [], ""
    known = _find(records, address)
    if known is not None and not (isinstance(known, dict) and known.get("secret")):
        return "address", [], ""
    keys, expired = [], False
    if known:
        keys.append((known["secret"], known.get("computer") or address))
    for computer, entry in records.items():
        if is_code(entry) and address:
            if entry_problem(entry):
                expired = True
            else:
                keys.append((entry.get("secret"), computer))
    keys = [(secret, computer) for secret, computer in keys if _SECRET.match(str(secret or ""))]
    if keys:
        return "key", keys, ""
    if expired:
        return "no", [], "the pairing code expired: make a new one on the computer and scan it"
    return "no", [], "this computer doesn't know the phone: scan the QR code in PhoneLink on the computer"


def proved(records, address, name, secret, computer):
    """The phone showed it has this key: file it under its own address. One code, one phone."""
    address = str(address).upper()
    before = _find(records, address)
    entry = dict(before) if isinstance(before, dict) else {"added": iso_now()}
    entry.update(name=name or address, secret=secret, computer=computer, verified=iso_now())
    kept = {key: value for key, value in records.items()
            if key.upper() != address and not (is_code(value) and value.get("secret") == secret)}
    kept[address] = entry
    return kept


# --------------------------------------------------- challenge / response ----
def response_mac(secret, nonce, address):
    """What the phone must send back for this challenge."""
    message = f"phonelink-auth-v1|{nonce}|{str(address).strip().upper()}".encode()
    return hmac.new(_key(secret), message, hashlib.sha256).hexdigest()


def server_mac(secret, nonce):
    """What this computer sends to prove it holds the same secret."""
    return hmac.new(_key(secret), f"phonelink-auth-v1-pc|{nonce}".encode(),
                    hashlib.sha256).hexdigest()


class Authenticator:
    """One phone's handshake for one connection. Not reused across reconnects."""

    def __init__(self, secret, address, max_attempts=MAX_ATTEMPTS, others=()):
        """``address`` is this computer's, from the code. ``others``: more (secret, address)
        pairs the phone may prove instead; ``secret`` and ``address`` end up as the proven one."""
        self.keys = [(key, str(where or "").strip().upper()) for key, where in [(secret, address), *others]]
        self.secret, self.address = self.keys[0]
        for key, _where in self.keys:
            _key(key)
        self.max_attempts = max(1, int(max_attempts))
        self.attempts = 0
        self.verified = False
        self._nonce = None
        self._verified_nonce = None
        self._used = set()

    def challenge(self):
        self._nonce = new_nonce()
        return {"type": "auth_challenge", "v": 1, "nonce": self._nonce}

    def stale(self, message):
        """Left over from a connection that dropped; the reply to this one is still to come."""
        return not self.verified and str(message.get("nonce") or "") != self._nonce

    @property
    def exhausted(self):
        return self.attempts >= self.max_attempts

    def verify(self, message):
        """(ok, reason) for a phone's ``auth_response``."""
        if self.verified:
            return False, "this session is already verified"
        if not isinstance(message, dict) or message.get("type") != "auth_response":
            return False, "not an authentication response"
        if not self._nonce:
            return False, "no challenge was sent"
        nonce = str(message.get("nonce") or "")
        if nonce != self._nonce:
            self.attempts += 1
            return False, "challenge mismatch"
        if nonce in self._used:
            self.attempts += 1
            return False, "replayed authentication response"
        supplied = str(message.get("mac") or "").strip().lower().encode()
        match = next((pair for pair in self.keys
                      if hmac.compare_digest(supplied, response_mac(pair[0], nonce, pair[1]).encode())), None)
        if match is None:
            self.attempts += 1
            return False, "wrong session key"
        self.secret, self.address = match
        self._used.add(nonce)
        self._verified_nonce = nonce
        self._nonce = None
        self.verified = True
        return True, ""

    def accept(self):
        if not self.verified or not self._verified_nonce:
            raise RuntimeError("nothing to accept")
        return {"type": "auth_ok", "v": 1, "mac": server_mac(self.secret, self._verified_nonce)}

    @staticmethod
    def reject(reason):
        return {"type": "auth_failed", "reason": str(reason or "authentication failed")[:200]}


# ------------------------------------------------------------ phone hello ----
def describe_hello(message):
    """Normalise the capabilities a phone reports; unknown fields stay absent."""
    message = message if isinstance(message, dict) else {}
    capabilities = message.get("capabilities")
    if not isinstance(capabilities, list):
        capabilities = []
    capabilities = [str(item) for item in capabilities if isinstance(item, str)]
    return {
        "protocol": message.get("protocol"),
        "app": message.get("app") or message.get("appVersion"),
        "model": message.get("model") or message.get("phone"),
        "android": message.get("android"),
        "capabilities": capabilities,
        "reports_auth": bool(message.get("auth") or "auth" in capabilities),
    }


def supports(hello, name):
    """True only when the phone actually listed a capability."""
    return name in (hello or {}).get("capabilities", [])


# ------------------------------------------------------------------ ledger ----
class ReconnectLedger:
    """Append-only record of link events, newest last on disk, newest first out."""

    def __init__(self, path, max_events=MAX_EVENTS):
        self.path = path
        self.max_events = max(10, int(max_events))
        self._lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return []
        events = data.get("events") if isinstance(data, dict) else None
        return [item for item in events if isinstance(item, dict)] if isinstance(events, list) else []

    def _save(self, events):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump({"events": events}, handle, indent=1)
        os.replace(temporary, self.path)

    def record(self, address, name, event, detail=""):
        if event not in EVENTS:
            raise ValueError(f"unknown session event {event!r}")
        entry = {"at": iso_now(), "address": str(address or "").upper(),
                 "name": str(name or ""), "event": event, "detail": str(detail or "")[:200]}
        with self._lock:
            events = self._load()
            events.append(entry)
            self._save(events[-self.max_events:])
        return entry

    def events(self, limit=100, address=None):
        """Newest first, optionally only one phone's."""
        items = list(reversed(self._load()))
        if address:
            wanted = str(address).upper()
            items = [item for item in items if str(item.get("address", "")).upper() == wanted]
        return items[:max(1, int(limit))]

    def clear(self):
        with self._lock:
            self._save([])

    def summary(self, address):
        """Counters the UI can show next to a phone."""
        events = list(reversed(self.events(limit=self.max_events, address=address)))
        counts = {name: 0 for name in EVENTS}
        for item in events:
            counts[item.get("event")] = counts.get(item.get("event"), 0) + 1
        last = events[-1] if events else None
        connected_since = None
        if last and last.get("event") == "connected":
            connected_since = last.get("at")
        return {
            "address": str(address or "").upper(),
            "connects": counts["connected"],
            "reconnects": max(0, counts["connected"] - 1),
            "drops": counts["disconnected"],
            "auth_ok": counts["auth_ok"],
            "auth_failures": counts["auth_failed"],
            "rejected": counts["rejected"],
            "last_at": (last or {}).get("at"),
            "last_event": (last or {}).get("event"),
            "last_detail": (last or {}).get("detail"),
            "connected_since": connected_since,
        }

"""
End-to-end encryption for the internet link (remote_access.py) and the Wi-Fi link
(wifi_link.py); RelayCrypto.java on the phone, Relay.cs on Windows. Whoever
carries the bytes can't read or change them.

Both sides hold the same random 32-byte key, sent once over Bluetooth. Each
connection does its own handshake:

  phone    {"v":1,"kid","nonce","pub"}     kid names the key without revealing it
  laptop   {"nonce","pub","mac"}           proves the laptop has the key
  phone    {"mac"}                         proves the phone has it

pub is a throwaway P-256 key (X.509 DER), so recorded traffic stays unreadable
even if the shared key leaks later. Everything after is AES-256-GCM with one key
per direction and a frame counter as the nonce: a repeated, reordered or changed
frame fails to decrypt and ends the connection.

What it is for (RELAY, LAN, PAIR) goes into everything that is derived, so a
handshake for one is worthless for another. The three languages are held together
by tests/vectors/.
"""

import base64
import hashlib
import hmac
import json
import os
from typing import NamedTuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class Purpose(NamedTuple):
    label: str
    id_name: str


RELAY = Purpose("phonelink-relay-v1", "phonelink-relay-id")
LAN = Purpose("phonelink-lan-v1", "phonelink-lan-id")
PAIR = Purpose("phonelink-pair-v1", "phonelink-pair-id")      # the key is the QR code's one-time secret
# How every P-256 key starts in X.509 DER: anything else isn't one.
P256 = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004")


class RelayError(Exception):
    pass


def b64(data):
    return base64.b64encode(data).decode("ascii")


def unb64(text):
    """Only the one correct way to write it: the text itself goes into the transcript."""
    try:
        data = base64.b64decode(str(text), validate=True)
    except ValueError as error:
        raise RelayError("bad base64") from error
    if b64(data) != text:
        raise RelayError("bad base64")
    return data


def _check_nonce(text):
    if len(unb64(text)) != 32:
        raise RelayError("bad nonce")


def _name(key, what):
    return hmac.new(key, what.encode(), hashlib.sha256).hexdigest()[:32]


def key_id(key, purpose=RELAY):
    return _name(key, purpose.id_name)


def room_id(key):
    """Where the phone calls on the relay Worker."""
    return _name(key, "phonelink-room-id")


def _hkdf(secret, salt, info, length):
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info.encode()).derive(secret)


# ----------------------------------------------------------------- handshake --
def new_pair():
    private = ec.generate_private_key(ec.SECP256R1())
    return private, b64(private.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))


def agree(private, peer_pub):
    der = unb64(peer_pub)
    if len(der) != 91 or not der.startswith(P256):
        raise RelayError("bad public key")
    try:
        public = serialization.load_der_public_key(der)
        return private.exchange(ec.ECDH(), public)
    except (ValueError, TypeError, AttributeError) as error:
        raise RelayError("bad public key") from error


def derive(key, shared, kid, phone_nonce, phone_pub, pc_nonce, pc_pub, purpose=RELAY):
    """(phone→pc key, pc→phone key, pc proof, phone proof, transcript)"""
    transcript = hashlib.sha256("\n".join(
        (purpose.label, kid, phone_nonce, phone_pub, pc_nonce, pc_pub)).encode()).digest()
    keys = _hkdf(key + shared, transcript, purpose.label, 128)
    proof = lambda part: hmac.new(part, transcript, hashlib.sha256).hexdigest()
    return keys[:32], keys[32:64], proof(keys[64:96]), proof(keys[96:]), transcript


def number(transcript, reveal):
    """The six digits both screens show while pairing over Wi-Fi.

    ``reveal`` is what the phone's nonce was the hash of, sent only after the
    computer's answer: so somebody in the middle can't try keys until both screens
    show the same number."""
    digest = hashlib.sha256(b"phonelink-pair-number" + transcript + reveal).digest()
    return f"{int.from_bytes(digest[:8], 'big') % 1_000_000:06d}"


class Box:
    """Encrypts what we send and decrypts what arrives, in order."""

    def __init__(self, send_key, recv_key):
        self._send, self._recv = AESGCM(send_key), AESGCM(recv_key)
        self._sent = self._received = 0

    def seal(self, data):
        nonce = self._sent.to_bytes(12, "big")
        self._sent += 1
        return self._send.encrypt(nonce, bytes(data), None)

    def open(self, data):
        try:
            plain = self._recv.decrypt(self._received.to_bytes(12, "big"), bytes(data), None)
        except InvalidTag as error:
            raise RelayError("a frame was changed, repeated or out of order") from error
        self._received += 1
        return plain


def _fields(text, *names):
    try:
        message = json.loads(text)
        return [str(message[name]) for name in names]
    except (ValueError, KeyError, TypeError) as error:
        raise RelayError("bad handshake") from error


class PcHandshake:
    """The computer's side. ``key_for(kid)`` gives the key or None."""

    def __init__(self, key_for, purpose=RELAY):
        self.key_for, self.purpose = key_for, purpose
        self.kid = self.number = None
        self._own = lambda: (*new_pair(), b64(os.urandom(32)))      # replaced by the vector tests only

    def answer(self, hello):
        kid, nonce, pub = _fields(hello, "kid", "nonce", "pub")
        key = self.key_for(kid)
        if key is None:
            raise RelayError("unknown key")
        _check_nonce(nonce)
        self.kid, self._nonce = kid, nonce
        private, my_pub, my_nonce = self._own()
        self._in, self._out, mine, self._theirs, self._transcript = derive(
            key, agree(private, pub), kid, nonce, pub, my_nonce, my_pub, self.purpose)
        return json.dumps({"nonce": my_nonce, "pub": my_pub, "mac": mine})

    def finish(self, message):
        (mac,) = _fields(message, "mac")
        if not hmac.compare_digest(mac.encode(), self._theirs.encode()):
            raise RelayError("the phone doesn't have the key")
        if self.purpose is PAIR:
            (text,) = _fields(message, "reveal")
            reveal = unb64(text)
            if len(reveal) != 32 or b64(hashlib.sha256(reveal).digest()) != self._nonce:
                raise RelayError("the phone changed its mind")
            self.number = number(self._transcript, reveal)
        return Box(self._out, self._in)


class PhoneHandshake:
    """The phone's side, for tests (RelayCrypto.java is the real one)."""

    def __init__(self, key, purpose=RELAY):
        self.key, self.purpose, self.number = key, purpose, None
        self.private, self.pub = new_pair()
        self.reveal = os.urandom(32)
        self.nonce = b64(hashlib.sha256(self.reveal).digest())

    def hello(self):
        return json.dumps({"v": 1, "kid": key_id(self.key, self.purpose), "nonce": self.nonce, "pub": self.pub})

    def finish(self, answer):
        nonce, pub, mac = _fields(answer, "nonce", "pub", "mac")
        _check_nonce(nonce)
        out, into, theirs, mine, transcript = derive(
            self.key, agree(self.private, pub), key_id(self.key, self.purpose), self.nonce, self.pub, nonce, pub,
            self.purpose)
        if not hmac.compare_digest(mac.encode(), theirs.encode()):
            raise RelayError("the computer doesn't have the key")
        last = {"mac": mine}
        if self.purpose is PAIR:
            last["reveal"] = b64(self.reveal)
            self.number = number(transcript, self.reveal)
        return json.dumps(last), Box(out, into)

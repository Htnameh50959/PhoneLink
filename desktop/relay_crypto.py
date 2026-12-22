"""
End-to-end encryption for the internet link (remote_access.py; RelayCrypto.java
on the phone). Cloudflare carries the bytes but can't read or change them.

Both sides hold the same random 32-byte key, sent once over Bluetooth. Each
WebSocket does its own handshake:

  phone    {"v":1,"kid","nonce","pub"}     kid names the key without revealing it
  laptop   {"nonce","pub","mac"}           proves the laptop has the key
  phone    {"mac"}                         proves the phone has it

pub is a throwaway P-256 key (X.509 DER), so recorded traffic stays unreadable
even if the shared key leaks later. Everything after is AES-256-GCM with one key
per direction and a frame counter as the nonce: a repeated, reordered or changed
frame fails to decrypt and ends the connection.
"""

import base64
import hashlib
import hmac
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

LABEL = "phonelink-relay-v1"


class RelayError(Exception):
    pass


def b64(data):
    return base64.b64encode(data).decode("ascii")


def unb64(text):
    try:
        return base64.b64decode(str(text), validate=True)
    except ValueError as error:
        raise RelayError("bad base64") from error


def _name(key, what):
    return hmac.new(key, what.encode(), hashlib.sha256).hexdigest()[:32]


def key_id(key):
    return _name(key, "phonelink-relay-id")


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
    try:
        public = serialization.load_der_public_key(unb64(peer_pub))
        return private.exchange(ec.ECDH(), public)
    except (ValueError, TypeError, AttributeError) as error:
        raise RelayError("bad public key") from error


def derive(key, shared, kid, phone_nonce, phone_pub, pc_nonce, pc_pub):
    """(phone→pc key, pc→phone key, pc proof, phone proof)"""
    transcript = hashlib.sha256("\n".join(
        (LABEL, kid, phone_nonce, phone_pub, pc_nonce, pc_pub)).encode()).digest()
    keys = _hkdf(key + shared, transcript, LABEL, 128)
    proof = lambda part: hmac.new(part, transcript, hashlib.sha256).hexdigest()
    return keys[:32], keys[32:64], proof(keys[64:96]), proof(keys[96:])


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
    """The laptop's side. ``key_for(kid)`` gives the key or None."""

    def __init__(self, key_for):
        self.key_for = key_for
        self.kid = None

    def answer(self, hello):
        kid, nonce, pub = _fields(hello, "kid", "nonce", "pub")
        key = self.key_for(kid)
        if key is None:
            raise RelayError("unknown key")
        if len(unb64(nonce)) != 32:
            raise RelayError("bad nonce")
        self.kid = kid
        private, my_pub = new_pair()
        my_nonce = b64(os.urandom(32))
        self._in, self._out, mine, self._theirs = derive(
            key, agree(private, pub), kid, nonce, pub, my_nonce, my_pub)
        return json.dumps({"nonce": my_nonce, "pub": my_pub, "mac": mine})

    def finish(self, message):
        (mac,) = _fields(message, "mac")
        if not hmac.compare_digest(mac.encode(), self._theirs.encode()):
            raise RelayError("the phone doesn't have the key")
        return Box(self._out, self._in)


class PhoneHandshake:
    """The phone's side, for tests (RelayCrypto.java is the real one)."""

    def __init__(self, key):
        self.key = key
        self.private, self.pub = new_pair()
        self.nonce = b64(os.urandom(32))

    def hello(self):
        return json.dumps({"v": 1, "kid": key_id(self.key), "nonce": self.nonce, "pub": self.pub})

    def finish(self, answer):
        nonce, pub, mac = _fields(answer, "nonce", "pub", "mac")
        out, into, theirs, mine = derive(self.key, agree(self.private, pub), key_id(self.key),
                                         self.nonce, self.pub, nonce, pub)
        if not hmac.compare_digest(mac.encode(), theirs.encode()):
            raise RelayError("the computer doesn't have the key")
        return json.dumps({"mac": mine}), Box(out, into)

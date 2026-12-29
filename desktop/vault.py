"""
Encryption for the clipboard history on this computer (hub.py).

AES-256-GCM with one random key, which lives in the desktop's own key store: the
Secret Service that GNOME Keyring, KWallet and KeePassXC offer. The key is never
written anywhere else. Without a key store, or while it is locked, there is no
key, and then nothing is written to the history: it never falls back to plain text.
"""

import base64
import fcntl
import os
import threading
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ATTRIBUTES = {"application": "phonelink", "purpose": "clipboard-history"}
RETRY_S = 20            # after "no key", how long before the key store is asked again
WAIT_S = 4              # a key store that doesn't answer must not hold up the phone link
LOCK = os.path.expanduser("~/.local/share/phone-notify/vault.lock")

_lock = threading.Lock()
_key = None
_why = ""
_asked = 0.0


class NoKey(Exception):
    """There is no usable key store right now. The message is for people."""


def key(prompt=False):
    """The key, or None (``why()`` says why). ``prompt``: a person is at the window, so
    the key store may ask for its password; the background service never does that."""
    global _key, _why, _asked
    with _lock:
        if _key is None and (prompt or time.monotonic() - _asked > RETRY_S or not _asked):
            try:
                _key, _why = _from_store(prompt), ""
            except NoKey as error:
                _why = str(error)
            _asked = time.monotonic()
        return _key


def why():
    return _why


def seal(text):
    """Encrypted text for the database. Raises NoKey."""
    secret = key()
    if secret is None:
        raise NoKey(_why)
    nonce = os.urandom(12)
    return base64.b64encode(nonce + AESGCM(secret).encrypt(nonce, text.encode("utf-8", "replace"), b"clipboard")).decode()


def unseal(stored):
    """The text again, or None when it can't be read (no key, another key, or changed)."""
    secret = key()
    if secret is None:
        return None
    try:
        data = base64.b64decode(stored, validate=True)
        return AESGCM(secret).decrypt(data[:12], data[12:], b"clipboard").decode("utf-8")
    except (ValueError, TypeError, InvalidTag):
        return None


def _from_store(prompt):
    try:
        import gi
        gi.require_version("Secret", "1")
        from gi.repository import Gio, GLib, Secret
    except (ImportError, ValueError):
        raise NoKey("Install gir1.2-secret-1 to keep an encrypted history") from None
    cancel = Gio.Cancellable()
    timer = threading.Timer(120 if prompt else WAIT_S, cancel.cancel)
    timer.daemon = True
    timer.start()
    try:
        os.makedirs(os.path.dirname(LOCK), exist_ok=True)
        with open(LOCK, "w", encoding="utf-8") as lock:
            _hold(lock)         # the window and the service must not both make one
            return _find_or_make(Secret, cancel, prompt)
    except GLib.Error as error:
        raise NoKey("This desktop has no key store that answers (GNOME Keyring or KWallet), so no "
                    "history is kept") from error
    except OSError as error:
        raise NoKey(f"The history key could not be used: {error.strerror}") from error
    finally:
        timer.cancel()


def _hold(lock):
    for _ in range(WAIT_S * 10):
        try:
            return fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            time.sleep(0.1)
    raise NoKey("The key store is waiting for its password")


def _find_or_make(Secret, cancel, prompt):
    schema = Secret.Schema.new("com.phonelink.History", Secret.SchemaFlags.NONE,
                               {name: Secret.SchemaAttributeType.STRING for name in ATTRIBUTES})
    service = Secret.Service.get_sync(Secret.ServiceFlags.LOAD_COLLECTIONS, cancel)
    collection = Secret.Collection.for_alias_sync(service, Secret.COLLECTION_DEFAULT,
                                                  Secret.CollectionFlags.NONE, cancel)
    if not prompt and (collection is None or collection.get_locked()):
        raise NoKey("The desktop's key store is locked. Open Super Clipboard in PhoneLink to unlock it")
    found = Secret.password_lookup_sync(schema, ATTRIBUTES, cancel)
    if found is None:
        # An item that is there but stayed locked must never be replaced: its history would be lost.
        if service.search_sync(schema, ATTRIBUTES, Secret.SearchFlags.ALL, cancel):
            raise NoKey("The desktop's key store is locked")
        made = base64.b64encode(os.urandom(32)).decode()
        Secret.password_store_sync(schema, ATTRIBUTES, Secret.COLLECTION_DEFAULT,
                                   "PhoneLink clipboard history", made, cancel)
        found = Secret.password_lookup_sync(schema, ATTRIBUTES, cancel)
    try:
        secret = base64.b64decode(found or "", validate=True)
    except ValueError:
        secret = b""
    if len(secret) != 32:
        raise NoKey("The history key in the key store can't be used")
    return secret

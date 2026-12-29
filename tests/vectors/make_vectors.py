"""Makes relay.json and wifi_link.json: python3 make_vectors.py <folder with relay_crypto.py>
relay.json was made from version 1.3 before relay_crypto.py was changed; making it again must give the same file."""
import hashlib
import json
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, sys.argv[1])
import relay_crypto as rc  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = bytes(range(32))
PHONE = ec.derive_private_key(int.from_bytes(hashlib.sha256(b"phone").digest(), "big") >> 1, ec.SECP256R1())
PC = ec.derive_private_key(int.from_bytes(hashlib.sha256(b"computer").digest(), "big") >> 1, ec.SECP256R1())


def pub(private):
    return rc.b64(private.public_key().public_bytes(serialization.Encoding.DER,
                                                    serialization.PublicFormat.SubjectPublicKeyInfo))


def pkcs8(private):
    return rc.b64(private.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))


def case(purpose, frames):
    more = () if purpose is None else (purpose,)
    reveal = hashlib.sha256(b"reveal").digest()
    nonce = rc.b64(hashlib.sha256(b"n1" if purpose is None else reveal).digest())
    pc_nonce = rc.b64(hashlib.sha256(b"n2").digest())
    kid = rc.key_id(KEY, *more)
    d = rc.derive(KEY, rc.agree(PHONE, pub(PC)), kid, nonce, pub(PHONE), pc_nonce, pub(PC), *more)
    to_pc, to_phone, pc_proof, phone_proof = d[:4]
    box, back = rc.Box(to_pc, to_phone), rc.Box(to_phone, to_pc)
    out = {"key": KEY.hex(), "kid": kid, "phone_private": pkcs8(PHONE), "pc_private": pkcs8(PC),
           "phone_nonce": nonce, "phone_pub": pub(PHONE), "pc_nonce": pc_nonce, "pc_pub": pub(PC),
           "to_pc": to_pc.hex(), "to_phone": to_phone.hex(), "pc_proof": pc_proof, "phone_proof": phone_proof,
           "frames_to_pc": [[f.hex(), box.seal(f).hex()] for f in frames],
           "frames_to_phone": [[f.hex(), back.seal(f).hex()] for f in frames]}
    if purpose is not None:
        out["reveal"], out["number"] = rc.b64(reveal), rc.number(d[4], reveal)
    return out


def save(name, data):
    with open(os.path.join(HERE, name), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.write("\n")


RELAY_FRAMES = [b'{"open":"control"}', b"", b"\x00GET / HTTP/1.1\r\n\r\n", b"\x01\x00\x01\x00\x00"]
save("relay.json", {"relay": case(None, RELAY_FRAMES)})
if hasattr(rc, "LAN"):
    frames = [b'{"open":"control"}', b'\x01{"type":"clip', "\x00board\",\"text\":\"hé 😀\"}".encode(), b"\x00data", b"\x02"]
    save("wifi_link.json", {"lan": case(rc.LAN, frames), "pair": case(rc.PAIR, frames)})

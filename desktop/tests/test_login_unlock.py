"""Login unlock (desktop/login): the PAM helper and the phone conversation, with
temp folders and fake logind; never real PAM, Bluetooth or the real session."""
import base64
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "login"))
import pam_check  # noqa: E402
import phonelink_login as pl  # noqa: E402

ec = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ec")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402

ENV = {"PAM_TYPE": "auth", "PAM_USER": "hemanth"}


def approval(tmp_path, data, mode=0o600):
    path = tmp_path / "approval.json"
    path.write_text(json.dumps(data))
    os.chmod(path, mode)
    return path


# --------------------------------------------------------------- pam_check --
def test_fresh_approval_for_the_user_logs_in_once(tmp_path):
    approval(tmp_path, {"user": "hemanth", "expires": 1000})
    assert pam_check.check(ENV, str(tmp_path), now=990, require_root=False)
    assert not (tmp_path / "approval.json").exists()
    assert not pam_check.check(ENV, str(tmp_path), now=990, require_root=False)


@pytest.mark.parametrize("data,env,now", [
    ({"user": "hemanth", "expires": 1000}, ENV, 1001),                                  # expired
    ({"user": "someone", "expires": 1000}, ENV, 990),                                   # other user
    ({"user": "hemanth", "expires": 1000}, {"PAM_TYPE": "account", "PAM_USER": "hemanth"}, 990),
    ({"user": "root", "expires": 1000}, {"PAM_TYPE": "auth", "PAM_USER": "root"}, 990),
    ("not a dict", ENV, 990),
])
def test_refused_and_still_used_up(tmp_path, data, env, now):
    path = approval(tmp_path, data)
    assert not pam_check.check(env, str(tmp_path), now=now, require_root=False)
    if env.get("PAM_TYPE") == "auth" and env.get("PAM_USER") != "root":
        assert not path.exists()


def test_refuses_a_file_others_can_read_or_one_not_owned_by_root(tmp_path):
    approval(tmp_path, {"user": "hemanth", "expires": 1000}, mode=0o644)
    assert not pam_check.check(ENV, str(tmp_path), now=990, require_root=False)
    approval(tmp_path, {"user": "hemanth", "expires": 1000})
    assert not pam_check.check(ENV, str(tmp_path), now=990, require_root=True)  # tests don't run as root


def test_refuses_a_symlink(tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"user": "hemanth", "expires": 1000}))
    os.chmod(target, 0o600)
    (tmp_path / "approval.json").symlink_to(target)
    assert not pam_check.check(ENV, str(tmp_path), now=990, require_root=False)


def test_no_approval_means_password(tmp_path):
    assert not pam_check.check(ENV, str(tmp_path), now=990, require_root=False)


# ------------------------------------------------------------ conversation --
ADDR = "74:C5:30:B5:28:3E"


def phone_key():
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.DER,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)
    return key, base64.b64encode(public).decode()


def conversation(tmp_path, phones, clock, unlock=lambda user: False):
    (tmp_path / "conf").mkdir(exist_ok=True)
    (tmp_path / "run").mkdir(exist_ok=True)
    sent = []
    config = {"user": "hemanth", "phones": phones}
    convo = pl.Conversation(ADDR, config, sent.append, host="laptop", now=lambda: clock[0],
                            run_dir=str(tmp_path / "run"), config_dir=str(tmp_path / "conf"),
                            state=lambda user: "login_screen", unlock=unlock)
    return convo, sent, config


def sign(key, nonce):
    return base64.b64encode(key.sign(pl.challenge_text("laptop", "hemanth", nonce),
                                     ec.ECDSA(hashes.SHA256()))).decode()


def test_enroll_needs_the_window_then_stores_the_key(tmp_path):
    _key, public = phone_key()
    convo, sent, config = conversation(tmp_path, {ADDR: {}}, [100.0])
    convo.handle({"type": "login_enroll", "pubkey": public})
    assert sent[-1]["type"] == "login_error"
    pl.open_enroll_window(str(tmp_path / "run"))
    convo.handle({"type": "login_enroll", "pubkey": public, "phone": "vivo"})
    assert sent[-1]["type"] == "login_enrolled"
    assert config["phones"][ADDR]["pubkey"] == public
    assert not pl.enroll_open(str(tmp_path / "run"))           # one phone per window
    saved = json.loads((tmp_path / "conf" / "config.json").read_text())
    assert saved["phones"][ADDR]["pubkey"] == public
    assert oct(os.stat(tmp_path / "conf" / "config.json").st_mode & 0o777) == "0o600"


def test_signed_challenge_writes_one_approval(tmp_path):
    key, public = phone_key()
    clock = [100.0]
    convo, sent, _ = conversation(tmp_path, {ADDR: {"pubkey": public}}, clock)
    convo.handle({"type": "login_start"})
    nonce = sent[-1]["nonce"]
    convo.handle({"type": "login_approve", "sig": sign(key, nonce)})
    assert sent[-1]["type"] == "login_ok"
    run = str(tmp_path / "run")
    data = json.loads((tmp_path / "run" / "approval.json").read_text())
    assert data == {"user": "hemanth", "expires": 100.0 + pl.APPROVAL_S}
    assert pam_check.check(ENV, run, now=110, require_root=False)
    # the same signature again: the nonce is spent
    convo.handle({"type": "login_approve", "sig": sign(key, nonce)})
    assert sent[-1]["type"] == "login_error"


def test_session_unlocked_directly_leaves_no_approval(tmp_path):
    key, public = phone_key()
    convo, sent, _ = conversation(tmp_path, {ADDR: {"pubkey": public}}, [100.0], unlock=lambda user: True)
    convo.handle({"type": "login_start"})
    convo.handle({"type": "login_approve", "sig": sign(key, sent[-1]["nonce"])})
    assert sent[-1]["type"] == "login_ok" and sent[-1]["unlocked"]
    assert not (tmp_path / "run" / "approval.json").exists()


@pytest.mark.parametrize("bad", ["other_key", "late", "wrong_text", "garbage"])
def test_bad_approvals_are_refused(tmp_path, bad):
    key, public = phone_key()
    clock = [100.0]
    convo, sent, _ = conversation(tmp_path, {ADDR: {"pubkey": public}}, clock)
    convo.handle({"type": "login_start"})
    nonce = sent[-1]["nonce"]
    if bad == "other_key":
        sig = sign(phone_key()[0], nonce)
    elif bad == "late":
        clock[0] += pl.CHALLENGE_S + 1
        sig = sign(key, nonce)
    elif bad == "wrong_text":
        sig = base64.b64encode(key.sign(b"something else", ec.ECDSA(hashes.SHA256()))).decode()
    else:
        sig = "!!!"
    convo.handle({"type": "login_approve", "sig": sig})
    assert sent[-1]["type"] == "login_error"
    assert not (tmp_path / "run" / "approval.json").exists()


def test_unknown_phone_gets_nothing(tmp_path):
    convo, sent, _ = conversation(tmp_path, {}, [100.0])
    convo.handle({"type": "login_start"})
    assert sent[-1]["type"] == "login_error"


def test_approve_without_a_challenge_is_refused(tmp_path):
    key, public = phone_key()
    convo, sent, _ = conversation(tmp_path, {ADDR: {"pubkey": public}}, [100.0])
    convo.handle({"type": "login_approve", "sig": sign(key, "made-up")})
    assert sent[-1]["type"] == "login_error"


def test_config_survives_junk(tmp_path):
    (tmp_path / "config.json").write_text("[1, 2]")
    assert pl.load_config(str(tmp_path)) == {"user": None, "phones": {}}
    (tmp_path / "config.json").write_text(json.dumps({"user": "u", "phones": {"aa:bb": {}}}))
    assert pl.load_config(str(tmp_path))["phones"] == {"AA:BB": {}}

"""Recognise clipboard contents that should not be synced or kept in history.

Used for automatic PC → phone clipboard sync and for the shared clipboard
history. It is deliberately conservative: it flags things that are almost
certainly secrets (card numbers that pass the Luhn check, private keys, cloud
and API tokens, JWTs, and single "words" that look like generated passwords),
and leaves ordinary text alone. Pure functions, unit-tested.
"""

import re

_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_TOKENS = (
    ("an API key", re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}\b")),
    ("an API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("a GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("an AWS key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("a Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("a Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("a web token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
)


def luhn_ok(digits):
    total, double = 0, False
    for char in reversed(digits):
        value = int(char)
        if double:
            value *= 2
            if value > 9:
                value -= 9
        total += value
        double = not double
    return total % 10 == 0


def looks_like_password(text):
    """One token, 10–64 characters, mixing upper, lower, digits and symbols."""
    word = text.strip()
    if not 10 <= len(word) <= 64 or any(ch.isspace() for ch in word):
        return False
    if word.startswith(("http://", "https://", "www.")) or "@" in word.strip("@"):
        return False
    classes = sum((any(c.islower() for c in word), any(c.isupper() for c in word),
                   any(c.isdigit() for c in word), any(not c.isalnum() for c in word)))
    return classes == 4


def sensitive_reason(text):
    """Why ``text`` looks like a secret, or None."""
    if not text:
        return None
    sample = text if len(text) <= 20_000 else text[:20_000]
    if _PRIVATE_KEY.search(sample):
        return "a private key"
    for name, pattern in _TOKENS:
        if pattern.search(sample):
            return name
    for match in _CARD.finditer(sample):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and luhn_ok(digits) and len(set(digits)) > 1:
            return "a card number"
    if looks_like_password(sample):
        return "a password"
    return None


_CODE = re.compile(r"(?:[A-Za-z]{1,3}-)?\d{3,4}[ -]?\d{2,4}")
_CODE_WORDS = re.compile(r"\b(?:otp|passcode|pin|(?:verification|security|login|one[- ]time)\s+(?:code|password)|"
                         r"code)\b", re.IGNORECASE)


def short_lived(text):
    """A one-time code, or a short message with one: useful for minutes, then only a risk."""
    sample = str(text or "").strip()
    if _CODE.fullmatch(sample):
        return 5 <= sum(ch.isdigit() for ch in sample) <= 8
    return len(sample) <= 200 and bool(_CODE_WORDS.search(sample) and re.search(r"(?<!\d)\d{4,8}(?!\d)", sample))


def mask(text, reason=None):
    """What history shows instead of a secret."""
    reason = reason or sensitive_reason(text)
    return f"Hidden: looked like {reason} ({len(text)} characters)" if reason else text

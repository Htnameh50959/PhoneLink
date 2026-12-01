"""Secrets are recognised; ordinary text is left alone."""

import pytest

from clipboard_filter import luhn_ok, mask, sensitive_reason


@pytest.mark.parametrize("text, reason", [
    ("4111 1111 1111 1111", "a card number"),
    ("card: 5500-0000-0000-0004 exp 12/29", "a card number"),
    ("-----BEGIN OPENSSH PRIVATE KEY-----\nabc", "a private key"),
    ("export KEY=sk-ant-api03-" + "a" * 40, "an API key"),
    ("ghp_" + "A1b2" * 9, "a GitHub token"),
    ("AKIAIOSFODNN7EXAMPLE", "an AWS key"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.abcdefghijklmnop", "a web token"),
    ("Tr0ub4dor&3xyz", "a password"),
])
def test_secrets_are_flagged(text, reason):
    assert sensitive_reason(text) == reason


@pytest.mark.parametrize("text", [
    "Meet at 5 pm near the station",
    "https://example.com/Some-Path?x=1&Y=2",
    "1234 5678 9012 3456",              # fails Luhn
    "0000 0000 0000 0000",              # passes Luhn but is filler
    "hello.world@example.com",
    "Short1!",
    "",
])
def test_ordinary_text_passes(text):
    assert sensitive_reason(text) is None


def test_luhn_and_mask():
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112")
    assert mask("4111 1111 1111 1111").startswith("Hidden: looked like a card number")
    assert mask("plain") == "plain"

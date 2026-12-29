"""What the phone accepts from the outside (Rules.java): links, names, files that open by themselves, one-time codes."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import url_utils  # noqa: E402

SOURCE = HERE.parents[1] / "android/app/src/main/java/com/notifybridge/Rules.java"
pytestmark = pytest.mark.skipif(not shutil.which("javac"), reason="needs a JDK")


def q(text):
    """A Java string literal."""
    return "null" if text is None else json.dumps(text)


def head(data):
    return "new byte[]{" + ",".join(f"(byte){b}" for b in data) + "}"


@pytest.fixture(scope="module")
def ask(tmp_path_factory):
    folder = tmp_path_factory.mktemp("rules")

    def run(calls):
        lines = "".join(f"show(Rules.{c});\n" for c in calls)
        (folder / "Ask.java").write_text(
            "package com.notifybridge; class Ask { static void show(Object o) { "
            "System.out.println(o == null ? \"-\" : \"=\" + o); }\n"
            f"public static void main(String[] a) {{ {lines} }} }}", encoding="utf-8")
        subprocess.run(["javac", "-encoding", "UTF-8", "-d", folder, SOURCE, folder / "Ask.java"], check=True)
        out = subprocess.run(["java", "-Dstdout.encoding=UTF-8", "-cp", folder, "com.notifybridge.Ask"], check=True,
                             capture_output=True, encoding="utf-8").stdout.split("\n")[:len(calls)]
        return [None if o == "-" else {"=true": True, "=false": False}.get(o, o[1:]) for o in out]
    return run


LINKS = {
    "https://example.com/a?b=c#d": "https://example.com/a?b=c#d",
    " example.com ": "https://example.com",
    "HTTPS://Example.com": "https://Example.com",
    "http://192.168.1.4:8080/x": "http://192.168.1.4:8080/x",
    "https://example.com/a|b[1]": "https://example.com/a|b[1]",
    "javascript:alert(1)": None,
    "javascript://example.com/%0aalert(1)": None,
    "file:///etc/passwd": None,
    "intent://scan/#Intent;scheme=zxing;end": None,
    "content://sms": None,
    "https://user:pass@example.com": None,
    "https://google.com@evil.example": None,
    "https://": None,
    "https://example.com:99999/": None,
    "https://example.com\\@evil.example": None,
    "https://exa mple.com": None,
    "https://example.com/\nx": None,
    "": None,
    None: None,
}


def test_links(ask):
    assert dict(zip(LINKS, ask([f"link({q(u)})" for u in LINKS]))) == LINKS


def test_links_in_text(ask):
    texts = ["see https://example.com/a. Then", "(www.example.com)", "https://en.wikipedia.org/wiki/A_(b)",
             "no link here", "javascript:alert(1)", "https://user@evil.example then https://ok.example", "https://ok.example"]
    assert ask([f"firstLink({q(t)})" for t in texts]) == [url_utils.first_link(t) for t in texts]
    assert ask([f"onlyLink({q(t)})" for t in texts]) == [url_utils.only_link(t) for t in texts]


def test_names(ask):
    assert ask([f"deviceName({q(n)}, \"computer\")" for n in
                ("  My\n laptop ", "", None, "\u202egnp.exe", "\u200b", "x" * 200)]) == \
        ["My laptop", "computer", "computer", "gnp.exe", "computer", "x" * 60]


def test_file_names(ask):
    cases = {("a.jpg", "beach"): "beach.jpg", ("a.jpg", "beach.JPG"): "beach.JPG", ("a.jpg", "run.apk"): "run.apk.jpg",
             ("a.jpg", ".jpg"): None, ("a.jpg", "../x"): None, ("a.jpg", "b/c"): None, ("a.jpg", "b\\c"): None,
             ("a.jpg", ".."): None, ("a.jpg", ""): None, ("a.jpg", None): None, ("a.jpg", "a\nb"): None,
             ("a.jpg", "\u202egpj.b"): None, ("a.jpg", "x" * 200): None, ("notes", "ideas"): "ideas"}
    assert dict(zip(cases, ask([f"fileName({q(a)}, {q(b)})" for a, b in cases]))) == cases


def test_what_opens_by_itself(ask):
    png, pdf, webp = b"\x89PNG\r\n\x1a\n", b"%PDF-1.7", b"RIFF\0\0\0\0WEBP"
    cases = [("a.png", png, True), ("A.PNG", png, True), ("a.jpg", b"\xff\xd8\xff\xe0", True), ("a.webp", webp, True),
             ("a.gif", b"GIF89a", True), ("a.pdf", pdf, True), ("a.png", b"PK\x03\x04", False), ("a.apk", b"PK\x03\x04", False),
             ("a.html", b"<html>", False), ("a.png.apk", png, False), ("a.svg", b"<svg", False), ("a", png, False),
             ("a.png", b"", False), ("a.webp", b"RIFF\0\0\0\0WAVE", False)]
    assert ask([f"mayOpen({q(n)}, {head(d)})" for n, d, _ in cases]) == [ok for *_, ok in cases]


CODES = {
    "Your verification code is 482913": "482913",
    "G-482913 is your Google verification code.": "482913",
    "Your WhatsApp code: 123-456": "123456",
    "123 456 is your Instagram code": "123456",
    "Use 5512 as your login code": "5512",
    "482913 is your OTP for a payment of Rs 25000 on card ending 1234": "482913",
    "OTP for card ending 1234 is 778899. Do not share it.": "778899",
    "Payment of INR 45000 to SHOP. OTP: 991122": "991122",
    "Your code is AB12CD": "AB12CD",
    "Your security code is 12345678.": "12345678",
    "Meeting moved to 1530": None,
    "Use promo code 20262026 today": None,
    "Our zip code is 94103": None,
    "Code of conduct 2026": None,
    "Order 123456 shipped": None,
    "Your order number is 123456, verification done": None,
    "Call 9876543210 for the code": None,
    "Your code was used": None,
    "": None,
    None: None,
}


def test_codes(ask):
    assert dict(zip(CODES, ask([f"code({q(t)})" for t in CODES]))) == CODES


def test_long_messages_are_quick(ask):
    long = ["code " + "1234 " * 400, "code" + " " * 1900 + "x", "https://" + "a" * 7000 + ")" * 900]
    assert len(ask([f"code({q(t)})" for t in long] + [f"firstLink({q(long[2])})"])) == 4

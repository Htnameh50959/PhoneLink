"""Validation shared by URL actions in both directions."""

import re
from urllib.parse import urlsplit


def validate_http_url(value):
    message = "Enter a valid http or https link"
    if not isinstance(value, str):
        raise ValueError(message)

    url = value.strip()
    if not url or any(char.isspace() or ord(char) < 0x20 or ord(char) == 0x7f for char in url):
        raise ValueError(message)
    if "://" not in url:
        url = "https://" + url

    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        parsed.port
    except ValueError as error:
        raise ValueError(message) from error

    if (parsed.scheme.lower() not in ("http", "https") or not hostname
            or parsed.username is not None or parsed.password is not None):
        raise ValueError(message)
    return url


_LINK = re.compile(r"\b(?:https?://|www\.)[^\s<>\"'`]+", re.IGNORECASE)


def first_link(text):
    """The first web link in ``text``, ready to open, or None."""
    for match in _LINK.finditer(str(text or "")[:20_000]):
        found = match.group().rstrip(".,;:!?…")
        while found.endswith((")", "]", "}")) and found.count(found[-1]) > found.count(
                {")": "(", "]": "[", "}": "{"}[found[-1]]):
            found = found[:-1].rstrip(".,;:!?…")
        try:
            return validate_http_url(found)
        except ValueError:
            continue
    return None


def only_link(text):
    """The link when ``text`` is a web link and nothing else, or None."""
    text = str(text or "").strip()
    if not _LINK.match(text) or len(text.split()) != 1:
        return None
    try:
        return validate_http_url(text)
    except ValueError:
        return None

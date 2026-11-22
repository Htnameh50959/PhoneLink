"""Validation shared by URL actions in both directions."""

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

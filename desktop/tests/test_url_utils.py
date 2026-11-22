import pytest

from url_utils import validate_http_url


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://example.com/path?q=1", "https://example.com/path?q=1"),
        (" HTTP://example.com ", "HTTP://example.com"),
        ("https://[::1]:8443/", "https://[::1]:8443/"),
        ("example.com/path", "https://example.com/path"),
    ],
)
def test_accepts_http_and_https_urls(value, expected):
    assert validate_http_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        None,
        "ftp://example.com",
        "https:///missing-host",
        "https://" + "user" + "@" + "example.com",
        "https://example.com:invalid",
        "https://[invalid",
        "https://example.com/a b",
        "https://example.com/a\nb",
    ],
)
def test_rejects_invalid_or_unsafe_urls(value):
    with pytest.raises(ValueError, match="valid http or https"):
        validate_http_url(value)

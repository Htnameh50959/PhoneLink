"""What may open by itself when it arrives ("Continue on another device").

The sender can ask for a file to be opened ("open": true in prepare-upload), but
the decision is made here, on the receiving side: only if the person turned it on
for that device, only one file at a time, and only a picture or a PDF. The type is
read from the saved file's own name and first bytes, never from what the sender
said, so a program or a web page can't pass as a picture.
"""

import os
import re

_START = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
    ".pdf": (b"%PDF-",),
}


def may_open(path):
    """True for a regular file that is, by name and by content, a picture or a PDF."""
    starts = _START.get(os.path.splitext(str(path))[1].lower())
    if not starts or os.path.islink(path) or not os.path.isfile(path):
        return False
    try:
        with open(path, "rb") as handle:
            head = handle.read(16)
    except OSError:
        return False
    if not head.startswith(starts):
        return False
    return not str(path).lower().endswith(".webp") or head[8:12] == b"WEBP"


def device_name(value, fallback="phone"):
    """A name another device gives itself: one line, no control characters, at most 60 long."""
    if not isinstance(value, str):
        return fallback
    text = "".join(ch if ch.isprintable() else " " for ch in value)
    # Marks that reverse or hide text would let a name read as something else.
    text = re.sub("[\u200b-\u200f\u202a-\u202e\u2060-\u2069]", "", text)
    return " ".join(text.split())[:60].strip() or fallback

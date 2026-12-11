"""RFC 6238 TOTP for optional unattended 2FA refresh."""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time


def normalise(code: str) -> str:
    """Keep ASCII digits only, so authenticator spacing/dashes do not matter."""
    return "".join(ch for ch in (code or "") if ch.isascii() and ch.isdigit())


def totp_now(secret: str, digits: int = 6, period: int = 30) -> str:
    raw = (secret or "").replace(" ", "").replace("-", "").upper()
    if not raw:
        return ""
    key = base64.b32decode(raw + "=" * (-len(raw) % 8), casefold=True)
    counter = int(time.time()) // period
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code).zfill(digits)

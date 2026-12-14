"""Signed tokens for read-only shared links.

The database stores only the share record; the bearer token is signed with the
store's key so a link can be re-issued in the UI without keeping a second copy
of the secret. Format: ``<share id>.<expiry epoch>.<signature>``.
"""

from __future__ import annotations

import secrets
import time

from app.store import Store

MAX_EXPIRY_DAYS = 90
EXPIRY_CHOICES = (1, 7, 30, 90)


def new_id() -> str:
    return secrets.token_hex(8)


def expiry_from_days(days: int) -> float:
    days = max(1, min(MAX_EXPIRY_DAYS, int(days or 1)))
    return time.time() + days * 86400


def token_for(store: Store, share_id: str, expires_at: float) -> str:
    payload = f"{share_id}.{int(expires_at)}"
    return f"{payload}.{store.sign(payload)}"


def parse_token(store: Store, token: str) -> tuple[str, float] | None:
    """Return ``(share id, expiry)`` for a valid signature, else ``None``."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        return None
    share_id, raw_expiry, signature = parts
    if not share_id or not signature:
        return None
    try:
        expires_at = float(int(raw_expiry))
    except (TypeError, ValueError):
        return None
    if not store.verify(f"{share_id}.{int(expires_at)}", signature):
        return None
    return share_id, expires_at


def is_live(record: dict, now: float | None = None) -> bool:
    if not record:
        return False
    if record.get("revoked"):
        return False
    expires_at = float(record.get("expires_at") or 0)
    return expires_at > (now if now is not None else time.time())


def public_state(record: dict, now: float | None = None) -> str:
    if record.get("revoked"):
        return "revoked"
    if float(record.get("expires_at") or 0) <= (now if now is not None else time.time()):
        return "expired"
    return "active"

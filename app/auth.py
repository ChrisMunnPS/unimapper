"""Local accounts: password hashing, sign-in sessions and roles."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Optional

from app.store import ROLES, Store

COOKIE_NAME = "unimapper_session"
MIN_PASSWORD_LENGTH = 12
PBKDF2_ITERATIONS = 600_000
_DUMMY_HASH: Optional[str] = None


class AuthError(ValueError):
    pass


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def can_edit(self) -> bool:
        return self.role in ("admin", "editor")


LOCAL_USER = User(id=0, username="local", role="admin")


@dataclass(frozen=True)
class Session:
    token: str
    csrf: str
    user: User
    expires_at: float


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return "$".join(
        (
            "pbkdf2_sha256",
            str(PBKDF2_ITERATIONS),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_b64, digest_b64 = (encoded or "").split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        rounds = int(iterations)
        if rounds < 100_000 or rounds > 5_000_000:
            return False
        salt = base64.b64decode(salt_b64, validate=True)
        expected = base64.b64decode(digest_b64, validate=True)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False


def _dummy_hash() -> str:
    """Spend the same PBKDF2 time for unknown users, to blunt enumeration."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def validate_password(password: str) -> None:
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 1024:
        raise AuthError("Password is too long.")


def authenticate(store: Store, username: str, password: str) -> Optional[User]:
    record = store.get_user_by_username((username or "").strip())
    if not record:
        verify_password(password, _dummy_hash())
        return None
    if not verify_password(password, record["password_hash"]):
        return None
    return User(id=int(record["id"]), username=record["username"], role=record["role"])


def create_user(store: Store, username: str, password: str, role: str) -> User:
    if role not in ROLES:
        raise AuthError("Invalid role.")
    validate_password(password)
    record = store.create_user(username.strip(), hash_password(password), role)
    return User(id=int(record["id"]), username=record["username"], role=record["role"])


def start_session(
    store: Store,
    user: User,
    idle_seconds: float,
    max_seconds: float,
    user_agent: str = "",
) -> Session:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    now = time.time()
    expires = min(now + idle_seconds, now + max_seconds)
    store.create_session(
        token_hash(token),
        user.id,
        csrf,
        now,
        expires,
        user_agent,
    )
    return Session(token=token, csrf=csrf, user=user, expires_at=expires)


def resolve_session(
    store: Store,
    token: str,
    idle_seconds: float,
    max_seconds: float,
    touch_after: float = 300.0,
) -> Optional[Session]:
    if not token:
        return None
    digest = token_hash(token)
    record = store.get_session(digest)
    if not record:
        return None
    now = time.time()
    if now >= float(record["expires_at"]) or now >= float(record["created_at"]) + max_seconds:
        store.delete_session(digest)
        return None
    if now - float(record["last_seen"]) >= touch_after:
        expires = min(now + idle_seconds, float(record["created_at"]) + max_seconds)
        store.touch_session(digest, now, expires)
    else:
        expires = float(record["expires_at"])
    return Session(
        token=token,
        csrf=record["csrf"],
        user=User(id=int(record["id"]), username=record["username"], role=record["role"]),
        expires_at=expires,
    )


def end_session(store: Store, token: str) -> None:
    if token:
        store.delete_session(token_hash(token))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

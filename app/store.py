"""Small encrypted key/value store for controller sessions."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken


def _derive_key(secret: str) -> bytes:
    """Accept a real Fernet key, otherwise stretch a passphrase with PBKDF2."""
    candidate = (secret or "").strip().encode()
    if candidate:
        try:
            if len(base64.urlsafe_b64decode(candidate)) == 32:
                return candidate
        except Exception:
            pass
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        (secret or "").encode("utf-8"),
        b"unimapper/session-store/v1",
        600_000,
        dklen=32,
    )
    return base64.urlsafe_b64encode(digest)


def _restrict(path: Path) -> None:
    """Best-effort owner-only permissions for the session database and key."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class Store:
    def __init__(self, data_dir: Path | str, secret_key: str = "") -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        db_path = self.data_dir / "unimapper.sqlite3"
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute(
            "create table if not exists kv (key text primary key, value blob not null, updated real not null)"
        )
        self._conn.commit()
        _restrict(db_path)
        self._fernet = Fernet(_derive_key(secret_key) if secret_key else self._load_key())

    def _load_key(self) -> bytes:
        path = self.data_dir / "secret.key"
        if path.exists():
            data = path.read_bytes().strip()
            if len(data) != 44:
                raise ValueError(f"{path} is not a valid Fernet key. Remove it or set SECRET_KEY.")
            return data
        key = Fernet.generate_key()
        with open(path, "xb") as handle:
            handle.write(key)
        _restrict(path)
        return key

    def get(self, key: str) -> Optional[bytes]:
        with self._lock:
            row = self._conn.execute("select value from kv where key = ?", (key,)).fetchone()
        return bytes(row[0]) if row else None

    def set(self, key: str, value: bytes) -> None:
        import time

        with self._lock:
            self._conn.execute(
                "insert into kv(key, value, updated) values(?, ?, ?) "
                "on conflict(key) do update set value = excluded.value, updated = excluded.updated",
                (key, value, time.time()),
            )
            self._conn.commit()

    def delete(self, key: str) -> None:
        with self._lock:
            self._conn.execute("delete from kv where key = ?", (key,))
            self._conn.commit()

    def get_secret_json(self, key: str) -> Optional[Any]:
        raw = self.get(key)
        if not raw:
            return None
        try:
            return json.loads(self._fernet.decrypt(raw).decode("utf-8"))
        except (InvalidToken, ValueError, TypeError):
            return None

    def set_secret_json(self, key: str, value: Any) -> None:
        self.set(key, self._fernet.encrypt(json.dumps(value).encode("utf-8")))

    def close(self) -> None:
        with self._lock:
            self._conn.close()

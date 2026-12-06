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
    """Accept a real Fernet key, otherwise derive one deterministically."""
    candidate = (secret or "").strip().encode()
    if candidate:
        try:
            if len(base64.urlsafe_b64decode(candidate)) == 32:
                return candidate
        except Exception:
            pass
    return base64.urlsafe_b64encode(hashlib.sha256((secret or "unimapper").encode()).digest())


class Store:
    def __init__(self, data_dir: Path | str, secret_key: str = "") -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.data_dir / "unimapper.sqlite3", check_same_thread=False)
        self._conn.execute(
            "create table if not exists kv (key text primary key, value blob not null, updated real not null)"
        )
        self._conn.commit()
        self._fernet = Fernet(_derive_key(secret_key) if secret_key else self._load_key())

    def _load_key(self) -> bytes:
        path = self.data_dir / "secret.key"
        if path.exists():
            return path.read_bytes().strip()
        key = Fernet.generate_key()
        path.write_bytes(key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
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

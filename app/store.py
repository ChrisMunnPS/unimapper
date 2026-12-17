"""SQLite store: controller sessions, local accounts and diagram versions."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from cryptography.fernet import Fernet, InvalidToken

ROLES = ("admin", "editor", "viewer")
# Built-in guest demo account. A hidden row keeps the sessions table's user
# foreign key intact without exposing a real, editable account. The session
# layer presents it to callers as the public "guest" viewer.
GUEST_ROW_USERNAME = "__unimapper_guest__"
GUEST_PASSWORD_SENTINEL = "builtin:guest-demo"
RESERVED_USERNAMES = frozenset({"guest", GUEST_ROW_USERNAME})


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
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("pragma foreign_keys = on")
        self._conn.execute(
            "create table if not exists kv (key text primary key, value blob not null, updated real not null)"
        )
        self._conn.execute(
            """
            create table if not exists users (
                id integer primary key autoincrement,
                username text not null unique collate nocase,
                password_hash text not null,
                role text not null check (role in ('admin', 'editor', 'viewer')),
                created_at real not null,
                updated_at real not null
            )
            """
        )
        self._conn.execute(
            """
            create table if not exists sessions (
                token_hash text primary key,
                user_id integer not null references users(id) on delete cascade,
                csrf text not null,
                created_at real not null,
                last_seen real not null,
                expires_at real not null,
                user_agent text not null default ''
            )
            """
        )
        self._conn.execute(
            """
            create table if not exists diagram_versions (
                id text primary key,
                controller text not null default '',
                site text not null,
                site_name text not null default '',
                scope text not null,
                scope_label text not null default '',
                name text not null,
                note text not null default '',
                xml text not null,
                facts text not null default '{}',
                revision text not null,
                topology_at text not null default '',
                created_at real not null,
                created_by integer references users(id) on delete set null,
                created_by_name text not null default ''
            )
            """
        )
        columns = {
            row["name"]
            for row in self._conn.execute("pragma table_info(diagram_versions)").fetchall()
        }
        if "controller" not in columns:
            # Databases created before multi-controller support get an empty
            # controller; the app backfills it with the default controller.
            self._conn.execute(
                "alter table diagram_versions add column controller text not null default ''"
            )
        if "facts" not in columns:
            # Databases created before change tracking cannot diff old saves;
            # the Compare view explains that and asks for a new save.
            self._conn.execute(
                "alter table diagram_versions add column facts text not null default '{}'"
            )
        self._conn.execute(
            """
            create table if not exists shares (
                id text primary key,
                controller text not null default '',
                site text not null default '',
                site_name text not null default '',
                label text not null default '',
                filters text not null default '{}',
                redact integer not null default 1,
                include_report integer not null default 1,
                xml text not null default '',
                svg text not null default '',
                report_json text not null default '{}',
                revision text not null default '',
                generated_at text not null default '',
                created_at real not null,
                created_by integer references users(id) on delete set null,
                created_by_name text not null default '',
                expires_at real not null,
                revoked integer not null default 0,
                views integer not null default 0,
                last_viewed_at real not null default 0
            )
            """
        )
        self._conn.execute(
            "create index if not exists shares_scope on shares(controller, site, created_at desc)"
        )
        self._conn.execute(
            "create index if not exists diagram_versions_site on diagram_versions(site, created_at desc)"
        )
        self._conn.execute(
            "create index if not exists diagram_versions_scope on diagram_versions(site, scope, created_at desc)"
        )
        self._conn.execute(
            "create index if not exists diagram_versions_controller "
            "on diagram_versions(controller, site, created_at desc)"
        )
        # Seed the built-in guest row used only as a session owner. It is not
        # counted for setup, never listed as a local account and cannot log in
        # with a password (auth.authenticate handles the public guest/guest).
        now = time.time()
        self._conn.execute(
            "insert or ignore into users(username, password_hash, role, created_at, updated_at) "
            "values(?, ?, 'viewer', ?, ?)",
            (GUEST_ROW_USERNAME, GUEST_PASSWORD_SENTINEL, now, now),
        )
        self._conn.commit()
        _restrict(db_path)
        key = _derive_key(secret_key) if secret_key else self._load_key()
        self._key = key
        # Separate MAC key for bearer tokens; never used as the Fernet key.
        self._signing_key = hashlib.sha256(key + b"unimapper/share-token/v1").digest()
        self._fernet = Fernet(key)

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

    # -- signed tokens ---------------------------------------------------

    def sign(self, message: str) -> str:
        digest = hmac.new(
            self._signing_key, (message or "").encode("utf-8"), hashlib.sha256
        ).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def verify(self, message: str, signature: str) -> bool:
        expected = self.sign(message)
        return hmac.compare_digest(expected, (signature or "").strip())

    # -- local accounts -------------------------------------------------

    @staticmethod
    def _user(row: sqlite3.Row | None) -> Optional[dict]:
        return dict(row) if row else None

    def create_user(self, username: str, password_hash: str, role: str) -> dict:
        if role not in ROLES:
            raise ValueError("invalid_role")
        if (username or "").strip().lower() in RESERVED_USERNAMES:
            raise ValueError("username_reserved")
        now = time.time()
        with self._lock:
            try:
                cursor = self._conn.execute(
                    "insert into users(username, password_hash, role, created_at, updated_at) "
                    "values(?, ?, ?, ?, ?)",
                    (username, password_hash, role, now, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("username_taken") from exc
            self._conn.commit()
            row = self._conn.execute(
                "select id, username, role, created_at, updated_at from users where id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return dict(row)

    def create_first_admin(self, username: str, password_hash: str) -> dict:
        """Create the initial account, but only while the users table is empty."""
        if (username or "").strip().lower() in RESERVED_USERNAMES:
            raise ValueError("username_reserved")
        now = time.time()
        with self._lock:
            if (
                self._conn.execute(
                    "select count(*) from users where username <> ? collate nocase",
                    (GUEST_ROW_USERNAME,),
                ).fetchone()[0]
                > 0
            ):
                raise ValueError("setup_complete")
            try:
                cursor = self._conn.execute(
                    "insert into users(username, password_hash, role, created_at, updated_at) "
                    "values(?, ?, 'admin', ?, ?)",
                    (username, password_hash, now, now),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("username_taken") from exc
            self._conn.commit()
            row = self._conn.execute(
                "select id, username, role, created_at, updated_at from users where id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return dict(row)

    def get_user_by_username(self, username: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "select id, username, password_hash, role, created_at, updated_at "
                "from users where username = ? collate nocase and username <> ? collate nocase",
                (username, GUEST_ROW_USERNAME),
            ).fetchone()
        return self._user(row)

    def get_builtin_guest(self) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "select id, username, role from users where username = ? collate nocase",
                (GUEST_ROW_USERNAME,),
            ).fetchone()
        return self._user(row)

    def get_user(self, user_id: int) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "select id, username, role, created_at, updated_at from users "
                "where id = ? and username <> ? collate nocase",
                (user_id, GUEST_ROW_USERNAME),
            ).fetchone()
        return self._user(row)

    def list_users(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "select id, username, role, created_at, updated_at from users "
                "where username <> ? collate nocase order by username collate nocase",
                (GUEST_ROW_USERNAME,),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_users(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "select count(*) from users where username <> ? collate nocase",
                (GUEST_ROW_USERNAME,),
            ).fetchone()
        return int(row[0]) if row else 0

    def count_admins(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "select count(*) from users where role = 'admin' and username <> ? collate nocase",
                (GUEST_ROW_USERNAME,),
            ).fetchone()
        return int(row[0]) if row else 0

    def set_user_password(self, user_id: int, password_hash: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "update users set password_hash = ?, updated_at = ? "
                "where id = ? and username <> ? collate nocase",
                (password_hash, time.time(), user_id, GUEST_ROW_USERNAME),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def delete_user(self, user_id: int, acting_user_id: Optional[int] = None) -> bool:
        with self._lock:
            row = self._conn.execute(
                "select role, username from users where id = ?", (user_id,)
            ).fetchone()
            if not row:
                return False
            if str(row["username"]).lower() == GUEST_ROW_USERNAME.lower():
                raise ValueError("builtin_account")
            if acting_user_id is not None and int(user_id) == int(acting_user_id):
                raise ValueError("cannot_delete_self")
            if row["role"] == "admin":
                admins = self._conn.execute("select count(*) from users where role = 'admin'").fetchone()[0]
                if admins <= 1:
                    raise ValueError("last_admin")
            self._conn.execute("delete from users where id = ?", (user_id,))
            self._conn.commit()
        return True

    # -- app sessions ---------------------------------------------------

    def create_session(
        self,
        token_hash: str,
        user_id: int,
        csrf: str,
        created_at: float,
        expires_at: float,
        user_agent: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                "insert into sessions(token_hash, user_id, csrf, created_at, last_seen, expires_at, user_agent) "
                "values(?, ?, ?, ?, ?, ?, ?)",
                (token_hash, user_id, csrf, created_at, created_at, expires_at, user_agent[:200]),
            )
            self._conn.commit()

    def get_session(self, token_hash: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "select s.token_hash, s.csrf, s.created_at, s.last_seen, s.expires_at, "
                "u.id, u.username, u.role "
                "from sessions s join users u on u.id = s.user_id where s.token_hash = ?",
                (token_hash,),
            ).fetchone()
        return self._user(row)

    def touch_session(self, token_hash: str, last_seen: float, expires_at: float) -> None:
        with self._lock:
            self._conn.execute(
                "update sessions set last_seen = ?, expires_at = ? where token_hash = ?",
                (last_seen, expires_at, token_hash),
            )
            self._conn.commit()

    def delete_session(self, token_hash: str) -> None:
        with self._lock:
            self._conn.execute("delete from sessions where token_hash = ?", (token_hash,))
            self._conn.commit()

    def delete_sessions_for_user(self, user_id: int, keep_token_hash: str = "") -> None:
        with self._lock:
            if keep_token_hash:
                self._conn.execute(
                    "delete from sessions where user_id = ? and token_hash <> ?",
                    (user_id, keep_token_hash),
                )
            else:
                self._conn.execute("delete from sessions where user_id = ?", (user_id,))
            self._conn.commit()

    def prune_sessions(self, now: float) -> int:
        with self._lock:
            cursor = self._conn.execute("delete from sessions where expires_at <= ?", (now,))
            self._conn.commit()
        return cursor.rowcount

    # -- diagram versions ----------------------------------------------

    def save_version(self, record: dict) -> dict:
        columns = (
            "id",
            "controller",
            "site",
            "site_name",
            "scope",
            "scope_label",
            "name",
            "note",
            "xml",
            "facts",
            "revision",
            "topology_at",
            "created_at",
            "created_by",
            "created_by_name",
        )
        values = tuple(
            (record.get(column) or "")
            if column in ("controller", "facts")
            else record.get(column)
            for column in columns
        )
        with self._lock:
            self._conn.execute(
                f"insert into diagram_versions({', '.join(columns)}) "
                f"values({', '.join('?' for _ in columns)})",
                values,
            )
            self._conn.commit()
        summary = self.get_version(record["id"])
        if summary:
            summary.pop("xml", None)
        return summary or {}

    def list_versions(
        self,
        site: Optional[str] = None,
        limit: int = 200,
        controller: Optional[str] = None,
    ) -> list[dict]:
        query = (
            "select id, controller, site, site_name, scope, scope_label, name, note, revision, "
            "topology_at, created_at, created_by, created_by_name, length(xml) as size "
            "from diagram_versions"
        )
        clauses: list[str] = []
        params: list = []
        if controller:
            clauses.append("controller = ?")
            params.append(controller)
        if site:
            clauses.append("site = ?")
            params.append(site)
        if clauses:
            query += " where " + " and ".join(clauses)
        query += " order by created_at desc limit ?"
        with self._lock:
            rows = self._conn.execute(query, (*params, max(1, int(limit)))).fetchall()
        return [dict(row) for row in rows]

    def backfill_version_controller(self, controller: str) -> int:
        """Assign pre-multi-controller versions to the default controller."""
        if not controller:
            return 0
        with self._lock:
            cursor = self._conn.execute(
                "update diagram_versions set controller = ? where controller = ''",
                (controller,),
            )
            self._conn.commit()
        return cursor.rowcount

    def get_version(self, version_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "select * from diagram_versions where id = ?", (version_id,)
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["size"] = len(data.get("xml", "").encode("utf-8"))
        return data

    def delete_version(self, version_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("delete from diagram_versions where id = ?", (version_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    def prune_versions(
        self,
        site: str,
        scope: str,
        keep: int,
        controller: Optional[str] = None,
    ) -> int:
        if keep <= 0:
            return 0
        clauses = ["site = ?", "scope = ?"]
        params: list = [site, scope]
        if controller:
            clauses.append("controller = ?")
            params.append(controller)
        with self._lock:
            stale = self._conn.execute(
                f"select id from diagram_versions where {' and '.join(clauses)} "
                "order by created_at desc limit -1 offset ?",
                (*params, keep),
            ).fetchall()
            if not stale:
                return 0
            ids = [row["id"] for row in stale]
            self._conn.execute(
                f"delete from diagram_versions where id in ({', '.join('?' for _ in ids)})", ids
            )
            self._conn.commit()
        return len(ids)

    # -- read-only shares ------------------------------------------------

    def create_share(self, record: dict) -> dict:
        columns = (
            "id",
            "controller",
            "site",
            "site_name",
            "label",
            "filters",
            "redact",
            "include_report",
            "xml",
            "svg",
            "report_json",
            "revision",
            "generated_at",
            "created_at",
            "created_by",
            "created_by_name",
            "expires_at",
            "revoked",
            "views",
            "last_viewed_at",
        )
        defaults = {
            "controller": "",
            "site": "",
            "site_name": "",
            "label": "",
            "filters": "{}",
            "redact": 0,
            "include_report": 1,
            "xml": "",
            "svg": "",
            "report_json": "{}",
            "revision": "",
            "generated_at": "",
            "created_at": 0.0,
            "created_by": None,
            "created_by_name": "",
            "expires_at": 0.0,
            "revoked": 0,
            "views": 0,
            "last_viewed_at": 0.0,
        }
        values = tuple(
            record[column]
            if column in record and record[column] is not None
            else defaults[column]
            for column in columns
        )
        with self._lock:
            self._conn.execute(
                f"insert into shares({', '.join(columns)}) "
                f"values({', '.join('?' for _ in columns)})",
                values,
            )
            self._conn.commit()
        return self.get_share(record["id"]) or {}

    def get_share(self, share_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("select * from shares where id = ?", (share_id,)).fetchone()
        return dict(row) if row else None

    def list_shares(
        self,
        controller: Optional[str] = None,
        site: Optional[str] = None,
        limit: int = 100,
    ) -> list[dict]:
        query = (
            "select id, controller, site, site_name, label, filters, redact, include_report, "
            "revision, generated_at, created_at, created_by_name, expires_at, revoked, views, "
            "last_viewed_at from shares"
        )
        clauses: list[str] = []
        params: list = []
        if controller:
            clauses.append("controller = ?")
            params.append(controller)
        if site:
            clauses.append("site = ?")
            params.append(site)
        if clauses:
            query += " where " + " and ".join(clauses)
        query += " order by created_at desc limit ?"
        with self._lock:
            rows = self._conn.execute(query, (*params, max(1, int(limit)))).fetchall()
        return [dict(row) for row in rows]

    def revoke_share(self, share_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "update shares set revoked = 1 where id = ?", (share_id,)
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def delete_share(self, share_id: str) -> bool:
        with self._lock:
            cursor = self._conn.execute("delete from shares where id = ?", (share_id,))
            self._conn.commit()
        return cursor.rowcount > 0

    def record_share_view(self, share_id: str, now: float) -> None:
        with self._lock:
            self._conn.execute(
                "update shares set views = views + 1, last_viewed_at = ? where id = ?",
                (now, share_id),
            )
            self._conn.commit()

    def prune_shares(self, before: float) -> int:
        """Drop revoked or expired shares whose expiry is older than ``before``."""
        with self._lock:
            cursor = self._conn.execute(
                "delete from shares where expires_at < ?", (before,)
            )
            self._conn.commit()
        return cursor.rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()

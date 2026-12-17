import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth, versions
from app.controllers.demo import demo_snapshot
from app.graph import Filters
from app.store import Store


class PasswordTests(unittest.TestCase):
    def test_hash_round_trip_and_rejection(self):
        encoded = auth.hash_password("correct horse battery staple")
        self.assertTrue(encoded.startswith("pbkdf2_sha256$"))
        self.assertTrue(auth.verify_password("correct horse battery staple", encoded))
        self.assertFalse(auth.verify_password("wrong password", encoded))
        self.assertFalse(auth.verify_password("x", "not-a-hash"))

    def test_short_password_is_rejected(self):
        with self.assertRaises(auth.AuthError):
            auth.validate_password("short")


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(self._tmp.name, secret_key="test-secret")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.store.close)

    def test_first_admin_can_only_be_created_once(self):
        record = self.store.create_first_admin("admin", auth.hash_password("a-long-password"))
        self.assertEqual(record["role"], "admin")
        self.assertEqual(self.store.count_users(), 1)
        with self.assertRaises(ValueError):
            self.store.create_first_admin("second", auth.hash_password("another-password"))

    def test_self_and_last_admin_deletes_are_blocked(self):
        admin = self.store.create_first_admin("admin", auth.hash_password("a-long-password"))
        editor = auth.create_user(self.store, "editor", "another-long-password", "editor")
        self.store.delete_user(editor.id, acting_user_id=admin["id"])
        self.assertIsNone(self.store.get_user(editor.id))
        with self.assertRaises(ValueError):
            self.store.delete_user(admin["id"], acting_user_id=admin["id"])
        with self.assertRaises(ValueError):
            self.store.delete_user(admin["id"], acting_user_id=None)

    def test_sessions_resolve_and_expire(self):
        record = self.store.create_first_admin("admin", auth.hash_password("a-long-password"))
        user = auth.User(id=record["id"], username="admin", role="admin")
        session = auth.start_session(self.store, user, 3600, 7200)
        resolved = auth.resolve_session(self.store, session.token, 3600, 7200)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.user.username, "admin")
        self.assertEqual(resolved.csrf, session.csrf)
        self.assertIsNone(auth.resolve_session(self.store, "tampered", 3600, 7200))
        self.assertIsNone(
            auth.resolve_session(self.store, session.token, 3600, -1)
        )

    def test_password_change_can_invalidate_sessions(self):
        record = self.store.create_first_admin("admin", auth.hash_password("a-long-password"))
        user = auth.User(id=record["id"], username="admin", role="admin")
        first = auth.start_session(self.store, user, 3600, 7200)
        second = auth.start_session(self.store, user, 3600, 7200)
        self.store.delete_sessions_for_user(user.id, keep_token_hash=auth.token_hash(first.token))
        self.assertIsNotNone(auth.resolve_session(self.store, first.token, 3600, 7200))
        self.assertIsNone(auth.resolve_session(self.store, second.token, 3600, 7200))


class GuestAccountTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(self._tmp.name, secret_key="test-secret")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.store.close)

    def test_guest_login_creates_read_only_session(self):
        guest = auth.authenticate(self.store, "guest", "guest")
        self.assertIsNotNone(guest)
        self.assertEqual(guest.username, "guest")
        self.assertEqual(guest.role, "viewer")
        self.assertTrue(guest.is_guest)
        self.assertFalse(guest.is_admin)
        self.assertFalse(guest.can_edit)

        session = auth.start_session(self.store, guest, 3600, 7200)
        resolved = auth.resolve_session(self.store, session.token, 3600, 7200)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.user.username, "guest")
        self.assertTrue(resolved.user.is_guest)
        self.assertFalse(resolved.user.can_edit)
        self.assertEqual(resolved.csrf, session.csrf)

    def test_guest_rejects_wrong_password_and_hidden_row_username(self):
        self.assertIsNone(auth.authenticate(self.store, "guest", "Guest"))
        self.assertIsNone(auth.authenticate(self.store, "guest", ""))
        self.assertIsNone(auth.authenticate(self.store, "__unimapper_guest__", "guest"))
        self.assertIsNone(auth.authenticate(self.store, "__unimapper_guest__", "builtin:guest-demo"))
        ok = auth.authenticate(self.store, "GUEST", "guest")
        self.assertIsNotNone(ok)
        self.assertTrue(ok.is_guest)

    def test_guest_is_hidden_from_accounts_and_setup_counts_real_users(self):
        self.assertEqual(self.store.count_users(), 0)
        self.assertEqual(self.store.count_admins(), 0)
        self.assertEqual(self.store.list_users(), [])
        record = self.store.create_first_admin("admin", auth.hash_password("a-long-password"))
        self.assertEqual(record["username"], "admin")
        self.assertEqual(self.store.count_users(), 1)
        self.assertEqual([row["username"] for row in self.store.list_users()], ["admin"])

        with self.assertRaises(ValueError) as reserved:
            self.store.create_user("Guest", auth.hash_password("another-long-password"), "viewer")
        self.assertEqual(str(reserved.exception), "username_reserved")
        with self.assertRaises(auth.AuthError):
            auth.create_user(self.store, "guest", "another-long-password", "viewer")

        hidden = self.store.get_builtin_guest()
        self.assertIsNotNone(hidden)
        self.assertIsNone(self.store.get_user(int(hidden["id"])))
        self.assertFalse(self.store.set_user_password(int(hidden["id"]), "changed"))
        with self.assertRaises(ValueError) as builtin:
            self.store.delete_user(int(hidden["id"]))
        self.assertEqual(str(builtin.exception), "builtin_account")

    def test_setup_rejects_reserved_guest_username(self):
        with self.assertRaises(ValueError) as reserved:
            self.store.create_first_admin("guest", auth.hash_password("a-long-password"))
        self.assertEqual(str(reserved.exception), "username_reserved")
        self.assertEqual(self.store.count_users(), 0)


class VersionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(self._tmp.name, secret_key="test-secret")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.store.close)

    def _record(self, name, scope, revision, created_at):
        return {
            "id": name,
            "site": "default",
            "site_name": "Default",
            "scope": scope,
            "scope_label": scope,
            "name": name,
            "note": "",
            "xml": "<mxfile><diagram/></mxfile>",
            "revision": revision,
            "topology_at": "2026-12-07T00:00:00+00:00",
            "created_at": created_at,
            "created_by": None,
            "created_by_name": "local",
        }

    def test_scope_is_stable_and_focus_is_case_insensitive(self):
        first = Filters(focus="AP-Lobby")
        second = Filters(focus="  ap-lobby ")
        self.assertEqual(versions.scope_key(first), versions.scope_key(second))
        self.assertIn("focus: AP-Lobby", versions.scope_label(first))

    def test_scope_separates_port_placement(self):
        inline = Filters(ports_on_devices=False)
        cards = Filters(ports_on_devices=True)
        self.assertNotEqual(versions.scope_key(inline), versions.scope_key(cards))
        self.assertIn("ports on cards", versions.scope_label(cards))

    def test_revision_ignores_scan_time_but_tracks_topology(self):
        first = demo_snapshot()
        second = demo_snapshot()
        second.generated_at = first.generated_at.replace(year=2030)
        self.assertEqual(versions.snapshot_revision(first), versions.snapshot_revision(second))
        second.clients[0].online = not second.clients[0].online
        self.assertNotEqual(versions.snapshot_revision(first), versions.snapshot_revision(second))

    def test_revision_tracks_parent_uplink_port(self):
        first = demo_snapshot()
        second = demo_snapshot()
        device = next(item for item in second.devices if item.uplink and item.uplink.remote_port)
        device.uplink.remote_port = (device.uplink.remote_port % 8) + 1
        self.assertNotEqual(versions.snapshot_revision(first), versions.snapshot_revision(second))

    def test_latest_per_scope_and_outdated_badges(self):
        now = time.time()
        self.store.save_version(self._record("old", "a", "rev-1", now - 30))
        self.store.save_version(self._record("new", "a", "rev-1", now - 20))
        self.store.save_version(self._record("other", "b", "rev-1", now - 10))
        rows = self.store.list_versions("default")
        items = versions.annotate(rows, "a", "rev-2")
        by_name = {item["name"]: item for item in items}
        self.assertTrue(by_name["new"]["is_latest"])
        self.assertFalse(by_name["old"]["is_latest"])
        self.assertTrue(by_name["other"]["is_latest"])
        self.assertTrue(by_name["new"]["is_current_scope"])
        self.assertTrue(by_name["new"]["outdated"])
        self.assertTrue(by_name["other"]["latest_overall"])
        self.assertEqual(len(rows), 3)

    def test_retention_keeps_newest_versions(self):
        now = time.time()
        for index in range(5):
            self.store.save_version(self._record(f"v{index}", "a", "rev", now + index))
        removed = self.store.prune_versions("default", "a", keep=2)
        self.assertEqual(removed, 3)
        remaining = [row["name"] for row in self.store.list_versions("default")]
        self.assertEqual(remaining, ["v4", "v3"])

    def test_delete_version(self):
        self.store.save_version(self._record("one", "a", "rev", time.time()))
        self.assertTrue(self.store.delete_version("one"))
        self.assertFalse(self.store.delete_version("one"))
        self.assertEqual(self.store.list_versions("default"), [])


class DiagramXmlTests(unittest.TestCase):
    def test_accepts_mxfile_and_rejects_other_documents(self):
        versions.validate_drawio_xml("<mxfile><diagram/></mxfile>", 1024)
        with self.assertRaises(versions.InvalidDiagram):
            versions.validate_drawio_xml("<!DOCTYPE mxfile><mxfile/>", 1024)
        with self.assertRaises(versions.InvalidDiagram):
            versions.validate_drawio_xml("<html><body>hi</body></html>", 1024)
        with self.assertRaises(versions.InvalidDiagram):
            versions.validate_drawio_xml("<mxfile/>", 4)


if __name__ == "__main__":
    unittest.main()

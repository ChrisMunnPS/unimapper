import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.controllers.base import SiteInfo
from app.controllers.demo import DemoClient
from app.controllers.registry import (
    ControllerConfigError,
    ControllerRegistry,
    load_controllers,
)
from app.main import SnapshotCache
from app.store import Store


def make_settings(tmp: str, **overrides) -> Settings:
    return Settings(
        data_dir=Path(tmp),
        auth_mode="demo",
        controller_url="",
        unifi_site="default",
        **overrides,
    )


class ControllerFileTests(unittest.TestCase):
    def test_env_fallback_is_a_single_controller(self):
        with tempfile.TemporaryDirectory() as tmp:
            controllers, default = load_controllers(make_settings(tmp))
        self.assertEqual(default, "default")
        self.assertEqual([item.id for item in controllers], ["default"])
        self.assertEqual(controllers[0].auth_mode, "demo")

    def test_file_loads_multiple_controllers_and_env_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "controllers.json"
            path.write_text(
                json.dumps(
                    {
                        "default": "home",
                        "controllers": [
                            {"id": "home", "name": "Home", "auth_mode": "demo"},
                            {
                                "id": "office",
                                "name": "Office",
                                "url": "https://10.0.0.1",
                                "api_key_env": "TEST_OFFICE_KEY",
                                "allow_insecure_tls": True,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"TEST_OFFICE_KEY": "s3cret"}):
                controllers, default = load_controllers(
                    make_settings(tmp, controllers_file=str(path))
                )
        self.assertEqual(default, "home")
        self.assertEqual([item.id for item in controllers], ["home", "office"])
        office = controllers[1]
        self.assertEqual(office.auth_mode, "apikey")
        self.assertEqual(office.api_key, "s3cret")
        self.assertTrue(office.allow_insecure_tls)

    def test_missing_env_secret_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "controllers.json"
            path.write_text(
                json.dumps(
                    [
                        {
                            "id": "office",
                            "name": "Office",
                            "url": "https://10.0.0.1",
                            "auth_mode": "apikey",
                            "api_key_env": "TEST_MISSING_KEY",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ControllerConfigError) as raised:
                    load_controllers(make_settings(tmp, controllers_file=str(path)))
        self.assertIn("TEST_MISSING_KEY", str(raised.exception))

    def test_duplicate_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "controllers.json"
            path.write_text(
                json.dumps(
                    [
                        {"id": "home", "name": "Home", "auth_mode": "demo"},
                        {"id": "home", "name": "Again", "auth_mode": "demo"},
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ControllerConfigError):
                load_controllers(make_settings(tmp, controllers_file=str(path)))

    def test_guest_controller_id_is_reserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "controllers.json"
            path.write_text(
                json.dumps(
                    [
                        {
                            "id": "guest-demo",
                            "name": "Not really a guest",
                            "auth_mode": "demo",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ControllerConfigError) as raised:
                load_controllers(make_settings(tmp, controllers_file=str(path)))
        self.assertIn("guest-demo", str(raised.exception))

    def test_registry_hides_secrets_and_switches_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "controllers.json"
            path.write_text(
                json.dumps(
                    [
                        {"id": "home", "name": "Home", "auth_mode": "demo"},
                        {
                            "id": "office",
                            "name": "Office",
                            "url": "https://10.0.0.1",
                            "api_key": "top-secret",
                            "site": "branch",
                        },
                    ]
                ),
                encoding="utf-8",
            )
            settings = make_settings(tmp, controllers_file=str(path))
            controllers, default = load_controllers(settings)
            registry = ControllerRegistry(settings, None, controllers, default)

            public = registry.public()
            self.assertEqual(public["default"], "home")
            self.assertNotIn("top-secret", json.dumps(public))
            with self.assertRaises(ControllerConfigError):
                registry.config("nope")

            office = registry.config("office")
            per_controller = office.settings_for(settings)
            self.assertEqual(per_controller.unifi_api_key, "top-secret")
            self.assertEqual(per_controller.resolved_controller_url(), "https://10.0.0.1")
            self.assertEqual(per_controller.unifi_site, "branch")


class DemoSiteTests(unittest.TestCase):
    def test_demo_offers_two_sites(self):
        client = DemoClient()
        sites = asyncio.run(client.sites())
        self.assertEqual([site.id for site in sites], ["default", "branch"])

    def test_demo_branch_is_smaller(self):
        client = DemoClient()
        default = asyncio.run(client.snapshot())
        branch = asyncio.run(client.snapshot("branch"))

        self.assertEqual(default.site, "default")
        self.assertEqual(branch.site, "branch")
        self.assertEqual(branch.site_name, "Branch (Demo)")
        self.assertLess(len(branch.devices), len(default.devices))
        self.assertLess(len(branch.clients), len(default.clients))


class SnapshotCacheTests(unittest.TestCase):
    def test_entries_are_scoped_by_controller_and_site(self):
        cache = SnapshotCache(60)
        a = asyncio.run(DemoClient().snapshot("default"))
        b = asyncio.run(DemoClient().snapshot("branch"))
        cache.store(("home", "default"), a)
        cache.store(("office", "default"), b)
        cache.store(("home", "branch"), b)

        self.assertIs(cache.get(("home", "default")), a)
        self.assertIs(cache.get(("office", "default")), b)
        self.assertIs(cache.get(("home", "branch")), b)
        self.assertIsNone(cache.get(("office", "branch")))

        cache.clear_controller("home")
        self.assertIsNone(cache.get(("home", "default")))
        self.assertIs(cache.get(("office", "default")), b)

    def test_ttl_expiry(self):
        cache = SnapshotCache(60)
        cache.ttl = 0
        cache.store(("home", "default"), asyncio.run(DemoClient().snapshot()))
        self.assertIsNone(cache.get(("home", "default")))


class SiteInfoTests(unittest.TestCase):
    def test_site_defaults_are_stable(self):
        info = SiteInfo(id="default", name="Default")
        self.assertEqual(info.kind, "")
        self.assertEqual(info.name, "Default")


class VersionScopeTests(unittest.TestCase):
    @staticmethod
    def _record(version_id: str, controller: str) -> dict:
        return {
            "id": version_id,
            "controller": controller,
            "site": "default",
            "site_name": "Default",
            "scope": "a",
            "scope_label": "all",
            "name": version_id,
            "note": "",
            "xml": "<mxfile/>",
            "revision": "rev",
            "topology_at": "",
            "created_at": 1.0,
            "created_by": None,
            "created_by_name": "tester",
        }

    def test_versions_are_scoped_by_controller(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp, secret_key="test")
            try:
                store.save_version(self._record("home-version", "home"))
                store.save_version(self._record("office-version", "office"))
                home = store.list_versions("default", controller="home")
                office = store.list_versions("default", controller="office")
                self.assertEqual([row["id"] for row in home], ["home-version"])
                self.assertEqual([row["id"] for row in office], ["office-version"])
                self.assertEqual(len(store.list_versions("default")), 2)
            finally:
                store.close()

    def test_legacy_rows_are_backfilled(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp, secret_key="test")
            try:
                record = self._record("legacy", "")
                store.save_version(record)
                self.assertEqual(store.backfill_version_controller("home"), 1)
                rows = store.list_versions("default", controller="home")
                self.assertEqual([row["id"] for row in rows], ["legacy"])
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

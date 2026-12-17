import json
import os
import sys
import tempfile
import unittest
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

with warnings.catch_warnings():
    warnings.filterwarnings(
        "ignore", message="Using `httpx` with `starlette.testclient` is deprecated"
    )
    from fastapi.testclient import TestClient

from app import __version__
from app.config import get_settings
from app.controllers.base import ControllerStatus, SiteInfo
from app.controllers.demo import DemoClient, demo_snapshot


class _SecretClient(DemoClient):
    """A stand-in for a real controller whose data must never reach a guest."""

    async def snapshot(self, site: str | None = None):
        snap = demo_snapshot()
        snap.site = "default"
        snap.site_name = "REAL-SECRET-SITE"
        snap.controller = "https://real.example"
        snap.mode = "apikey"
        for index, client in enumerate(snap.clients):
            client.alias = ""
            client.hostname = f"real-secret-client-{index}"
            client.ip = f"10.99.0.{index + 10}"
            client.mac = f"aa:bb:cc:00:00:{index + 1:02x}"
            client.online = True
        return snap

    async def sites(self):
        return [SiteInfo(id="default", name="REAL-SECRET-SITE", kind="integration")]

    async def status(self):
        return ControllerStatus(
            mode="apikey",
            authenticated=True,
            site="REAL-SECRET-SITE",
            controller="https://real.example",
            detail="real controller",
        )


class ApiEndpointTests(unittest.TestCase):
    """Smoke tests for the FastAPI wiring around the module-level pipeline."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._env = patch.dict(
            os.environ,
            {
                "AUTH_MODE": "demo",
                "APP_AUTH": "off",
                "DATA_DIR": self._tmp.name,
                "DRAWIO_EMBED": "false",
                "CLIENT_PING_ENABLED": "false",
                "SNAPSHOT_TTL": "45",
            },
        )
        self._env.start()
        self.addCleanup(self._env.stop)
        get_settings.cache_clear()
        self.addCleanup(get_settings.cache_clear)

        from app.main import app

        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()
        self.addCleanup(self._client_cm.__exit__, None, None, None)

    def test_status_reports_version_and_keepalive_off_by_default(self):
        response = self.client.get("/api/status")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["version"], __version__)
        self.assertEqual(data["mode"], "demo")
        self.assertEqual(data["keepalive"], {"enabled": False})

    def test_diagram_endpoints_return_nested_locations_and_refresh(self):
        response = self.client.get("/api/diagram?clients=all")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        root = ET.fromstring(data["xml"])
        names = [diagram.get("name") for diagram in root.findall("diagram")]
        self.assertEqual(names[0], "Topology")
        self.assertIn("Locations", names)
        self.assertIn("container=1", data["xml"])
        self.assertEqual(data["width"], round(data["width"]))

        refreshed = self.client.get("/api/diagram?clients=all&refresh=1")
        self.assertEqual(refreshed.status_code, 200)

        svg = self.client.get("/api/preview.svg?clients=all")
        self.assertEqual(svg.status_code, 200)
        self.assertTrue(svg.text.startswith("<svg"))

    def test_report_endpoints_accept_refresh_and_redact(self):
        report = self.client.get("/api/report?refresh=1&redact=1")
        self.assertEqual(report.status_code, 200)
        payload = json.dumps(report.json())
        self.assertNotIn("10.0.0.", payload)
        self.assertNotIn("74:ac:b9", payload)
        self.assertNotIn("vault-nas", payload)

        html = self.client.get("/api/report.html?refresh=1&redact=1")
        self.assertEqual(html.status_code, 200)
        self.assertNotIn("10.0.0.", html.text)
        self.assertNotIn("74:ac:b9", html.text)
        self.assertNotIn("vault-nas", html.text)

        markdown = self.client.get("/api/report.md?refresh=1&redact=1")
        self.assertEqual(markdown.status_code, 200)
        self.assertNotIn("10.0.0.", markdown.text)
        self.assertNotIn("74:ac:b9", markdown.text)
        self.assertNotIn("vault-nas", markdown.text)

    def test_redacted_diagram_hides_addresses_and_names(self):
        response = self.client.get("/api/diagram?clients=all&redact=1")
        self.assertEqual(response.status_code, 200)
        xml = response.json()["xml"]
        for secret in ("10.0.0.", "74:ac:b9", "vault-nas", "iphone-jane"):
            self.assertNotIn(secret, xml)


class GuestLoginApiTests(unittest.TestCase):
    """guest/guest gets a read-only demo-only session that cannot see real data."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._env = patch.dict(
            os.environ,
            {
                "AUTH_MODE": "demo",
                "APP_AUTH": "local",
                "DATA_DIR": self._tmp.name,
                "DRAWIO_EMBED": "false",
                "CLIENT_PING_ENABLED": "false",
                "SNAPSHOT_TTL": "45",
            },
        )
        self._env.start()
        self.addCleanup(self._env.stop)
        get_settings.cache_clear()
        self.addCleanup(get_settings.cache_clear)

        from app.main import app

        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()
        self.addCleanup(self._client_cm.__exit__, None, None, None)
        state = self._client_cm.app.state
        # Replace the configured controller with a fake real-data source
        # before any request resolves it.
        state.registry._clients[state.registry.default] = _SecretClient()

    def _setup_admin_and_seed_real_data(self):
        response = self.client.post(
            "/api/setup",
            json={"username": "admin", "password": "a-very-long-admin-password"},
        )
        self.assertEqual(response.status_code, 201)
        admin = response.json()
        self.assertFalse(admin["user"]["is_guest"])
        csrf = admin["csrf"]

        diagram = self.client.get("/api/diagram?clients=all")
        self.assertEqual(diagram.status_code, 200)
        real_xml = diagram.json()["xml"]
        self.assertIn("real-secret-client-", real_xml)

        saved = self.client.post(
            "/api/versions",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "real-secret-version",
                "xml": real_xml,
                "controller": "default",
                "site": "default",
                "clients": "all",
            },
        )
        self.assertEqual(saved.status_code, 201)
        version_id = saved.json()["version"]["id"]

        store = self._client_cm.app.state.store
        store.create_share(
            {
                "id": "realshare",
                "controller": "default",
                "site": "default",
                "site_name": "REAL-SECRET-SITE",
                "label": "REAL-SECRET-SHARE",
                "created_by_name": "admin",
                "expires_at": 4102444800.0,
            }
        )
        # Sign out the admin before the guest session starts.
        self.assertEqual(
            self.client.post("/api/logout", headers={"X-CSRF-Token": csrf}).status_code,
            200,
        )
        return version_id

    def test_guest_login_scope_read_only_and_switching_back(self):
        version_id = self._setup_admin_and_seed_real_data()

        bad = self.client.post(
            "/api/login", json={"username": "guest", "password": "not-the-password"}
        )
        self.assertEqual(bad.status_code, 401)

        login = self.client.post(
            "/api/login", json={"username": "guest", "password": "guest"}
        )
        self.assertEqual(login.status_code, 200)
        guest = login.json()
        self.assertTrue(guest["authenticated"])
        self.assertEqual(guest["user"]["username"], "guest")
        self.assertTrue(guest["user"]["is_guest"])
        self.assertEqual(guest["user"]["role"], "viewer")
        self.assertFalse(guest["user"]["can_edit"])
        self.assertFalse(guest["user"]["is_admin"])
        csrf = guest["csrf"]

        # Session persists on the next request.
        session = self.client.get("/api/session").json()
        self.assertTrue(session["authenticated"])
        self.assertTrue(session["user"]["is_guest"])

        controllers = self.client.get("/api/controllers").json()
        self.assertEqual(controllers["default"], "guest-demo")
        self.assertEqual(
            [item["id"] for item in controllers["controllers"]], ["guest-demo"]
        )
        self.assertNotIn("REAL-SECRET", json.dumps(controllers))

        sites = self.client.get("/api/sites?controller=default").json()
        self.assertEqual([item["name"] for item in sites["sites"]], ["Default (Demo)", "Branch (Demo)"])
        self.assertNotIn("REAL-SECRET", json.dumps(sites))

        status = self.client.get("/api/status?controller=default").json()
        self.assertEqual(status["mode"], "demo")
        self.assertEqual(status["controller_id"], "guest-demo")
        self.assertEqual(status["controller_name"], "Guest demo")
        self.assertEqual(status["controller"], "demo://local")
        self.assertFalse(status["can_login"])
        self.assertEqual(status["keepalive"], {"enabled": False})
        self.assertTrue(status["user"]["is_guest"])

        preflight = self.client.get("/api/preflight?controller=default")
        self.assertEqual(preflight.status_code, 200)
        self.assertNotIn("REAL-SECRET", preflight.text)
        self.assertNotIn("real.example", preflight.text)

        diagram = self.client.get("/api/diagram?controller=default&clients=all")
        self.assertEqual(diagram.status_code, 200)
        payload = diagram.json()
        self.assertEqual(payload["site"], "Default (Demo)")
        for secret in ("REAL-SECRET", "real-secret-client", "10.99.0."):
            self.assertNotIn(secret, json.dumps(payload))

        for path in (
            "/api/report?controller=default",
            "/api/report.html?controller=default",
            "/api/report.md?controller=default",
            "/api/preview.svg?controller=default",
            "/api/diagram.drawio?controller=default&clients=all",
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertNotIn("REAL-SECRET", response.text, path)
            self.assertNotIn("real-secret-client", response.text, path)

        handover = self.client.get("/api/handover.zip?controller=default&clients=all")
        self.assertEqual(handover.status_code, 200)
        self.assertNotIn(b"REAL-SECRET", handover.content)
        self.assertNotIn(b"real-secret-client", handover.content)

        versions = self.client.get("/api/versions?controller=default&clients=all").json()
        names = [item["name"] for item in versions["versions"]]
        self.assertNotIn("real-secret-version", names)
        for path in (
            f"/api/versions/{version_id}",
            f"/api/versions/{version_id}.drawio",
            f"/api/versions/{version_id}/diff",
            f"/api/versions/{version_id}/diff?against={version_id}",
        ):
            self.assertEqual(self.client.get(path).status_code, 404, path)

        shares = self.client.get("/api/shares?controller=default").json()
        self.assertEqual(shares["shares"], [])

        # Read-only: every mutation is refused and real data is untouched.
        headers = {"X-CSRF-Token": csrf}
        denied = [
            self.client.post(
                "/api/setup",
                headers=headers,
                json={"username": "sneaky", "password": "a-very-long-password"},
            ),
            self.client.post(
                "/api/versions",
                headers=headers,
                json={"name": "guest-save", "xml": payload["xml"]},
            ),
            self.client.delete(f"/api/versions/{version_id}", headers=headers),
            self.client.post(
                "/api/shares",
                headers=headers,
                json={"controller": "default", "site": "default"},
            ),
            self.client.delete("/api/shares/realshare", headers=headers),
            self.client.get("/api/users"),
            self.client.post(
                "/api/users",
                headers=headers,
                json={"username": "other", "password": "another-long-password", "role": "viewer"},
            ),
            self.client.delete("/api/users/1", headers=headers),
            self.client.post(
                "/api/users/1/password",
                headers=headers,
                json={"password": "another-long-password"},
            ),
            self.client.post(
                "/api/auth/login?controller=default",
                headers=headers,
                json={"username": "admin", "password": "a-very-long-admin-password"},
            ),
            self.client.post(
                "/api/auth/totp?controller=default",
                headers=headers,
                json={"code": "123456"},
            ),
        ]
        self.assertEqual([response.status_code for response in denied], [403] * len(denied))
        for response in denied:
            self.assertNotIn("REAL-SECRET", response.text)
        store = self._client_cm.app.state.store
        self.assertEqual(
            [row["name"] for row in store.list_versions("default", controller="default")],
            ["real-secret-version"],
        )
        self.assertIsNotNone(store.get_share("realshare"))

        # Exit the guest demo and switch back to the real account.
        out = self.client.post("/api/logout", headers=headers)
        self.assertEqual(out.status_code, 200)
        after = self.client.get("/api/session").json()
        self.assertFalse(after["authenticated"])
        self.assertFalse(after["setup_required"])

        real_login = self.client.post(
            "/api/login",
            json={"username": "admin", "password": "a-very-long-admin-password"},
        )
        self.assertEqual(real_login.status_code, 200)
        real = real_login.json()
        self.assertFalse(real["user"]["is_guest"])
        self.assertTrue(real["user"]["is_admin"])
        real_csrf = real["csrf"]

        real_controllers = self.client.get("/api/controllers").json()
        self.assertEqual(real_controllers["default"], "default")
        self.assertNotIn(
            "guest-demo", [item["id"] for item in real_controllers["controllers"]]
        )
        real_status = self.client.get("/api/status?controller=default").json()
        self.assertEqual(real_status["mode"], "apikey")
        self.assertFalse(real_status["user"]["is_guest"])
        real_report = self.client.get("/api/report?controller=default")
        self.assertEqual(real_report.status_code, 200)
        self.assertIn("REAL-SECRET-SITE", real_report.text)
        real_version = self.client.get(f"/api/versions/{version_id}")
        self.assertEqual(real_version.status_code, 200)
        self.assertIn("real-secret-client-", real_version.json()["xml"])
        real_shares = self.client.get("/api/shares?controller=default").json()
        self.assertEqual([row["id"] for row in real_shares["shares"]], ["realshare"])
        reserved = self.client.post(
            "/api/users",
            headers={"X-CSRF-Token": real_csrf},
            json={"username": "guest", "password": "a-very-long-password", "role": "viewer"},
        )
        self.assertEqual(reserved.status_code, 409)
        self.assertIn("guest demo", reserved.json()["detail"])

    def test_fresh_install_still_requires_admin_setup(self):
        session = self.client.get("/api/session").json()
        self.assertTrue(session["setup_required"])
        self.assertFalse(session["authenticated"])
        reserved = self.client.post(
            "/api/setup",
            json={"username": "guest", "password": "a-very-long-admin-password"},
        )
        self.assertEqual(reserved.status_code, 409)
        self.assertIn("guest demo", reserved.json()["detail"])
        # The rejected attempt did not consume first-run setup.
        admin = self.client.post(
            "/api/setup",
            json={"username": "admin", "password": "a-very-long-admin-password"},
        )
        self.assertEqual(admin.status_code, 201)
        self.assertEqual(self.client.get("/api/session").json()["user"]["username"], "admin")


if __name__ == "__main__":
    unittest.main()

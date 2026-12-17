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


if __name__ == "__main__":
    unittest.main()

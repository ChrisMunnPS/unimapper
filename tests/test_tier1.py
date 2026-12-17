import copy
import io
import json
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import drawio, facts, handover, layout, preview, redact, report, shares
from app import graph as graph_mod
from app.controllers.base import ControllerStatus, SiteInfo
from app.controllers.demo import demo_snapshot
from app.models import Snapshot
from app.store import Store


class FactsDiffTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = demo_snapshot()
        self.facts = facts.snapshot_facts(self.snapshot)

    def test_fact_sheet_is_json_safe_and_counted(self):
        encoded = json.dumps(self.facts)
        self.assertTrue(encoded)
        self.assertEqual(self.facts["counts"]["devices"], len(self.snapshot.devices))
        self.assertEqual(self.facts["counts"]["clients"], len(self.snapshot.clients))
        self.assertTrue(facts.is_available(self.facts))

    def test_identical_snapshots_report_no_change(self):
        result = facts.diff(self.facts, copy.deepcopy(self.facts))
        self.assertTrue(result["available"])
        self.assertFalse(result["changed"])
        self.assertEqual(result["groups"], [])
        self.assertIn("No topology changes", result["headline"])

    def test_missing_facts_are_explained(self):
        result = facts.diff(None, self.facts)
        self.assertFalse(result["available"])
        self.assertIsNone(result["changed"])
        self.assertIn("change tracking", result["message"])

    def test_added_removed_and_changed_items_are_grouped(self):
        old = copy.deepcopy(self.facts)
        new = copy.deepcopy(self.facts)

        removed_mac = next(iter(new["devices"]))
        del new["devices"][removed_mac]
        new["devices"]["aa:bb:cc:dd:ee:ff"] = {
            "name": "New AP",
            "model": "U6-Pro",
            "online": True,
            "ip": "10.0.0.9",
            "firmware": "7.0.0",
            "ports": 1,
            "poe_used": 0.0,
        }
        changed_mac = next(iter(new["devices"]))
        new["devices"][changed_mac]["firmware"] = "9.9.9"

        removed_client = next(iter(new["clients"]))
        del new["clients"][removed_client]
        new["clients"]["11:22:33:44:55:66"] = {
            "hostname": "new-client",
            "wired": False,
            "online": True,
            "vlan": 20,
            "essid": "Corp",
            "ip": "10.0.0.20",
        }
        changed_client = next(iter(new["clients"]))
        new["clients"][changed_client]["ip"] = "10.0.0.99"

        new["networks"]["net-extra"] = {
            "name": "Extra",
            "vlan": 99,
            "subnet": "10.9.9.0/24",
            "enabled": True,
        }
        removed_network = next(iter(new["networks"]))
        del new["networks"][removed_network]
        changed_network = next(iter(new["networks"]))
        new["networks"][changed_network]["enabled"] = not new["networks"][changed_network][
            "enabled"
        ]

        new["wlans"]["wlan-extra"] = {
            "name": "Guest",
            "enabled": True,
            "security": "open",
            "vlan": 99,
        }
        first_health = next(iter(new["health"]))
        new["health"][first_health] = "error"

        result = facts.diff(old, new)
        self.assertTrue(result["changed"])
        group_ids = {group["id"] for group in result["groups"]}
        self.assertEqual(group_ids, {"devices", "clients", "networks", "wlans", "health"})
        kinds = {
            item["kind"]
            for group in result["groups"]
            for item in group["items"]
        }
        self.assertIn("added", kinds)
        self.assertIn("removed", kinds)
        self.assertIn("changed", kinds)
        counts = result["counts"]
        self.assertEqual(counts["devices_added"], 1)
        self.assertEqual(counts["devices_removed"], 1)
        self.assertEqual(counts["devices_changed"], 1)
        self.assertEqual(counts["clients_added"], 1)
        self.assertEqual(counts["clients_removed"], 1)
        self.assertEqual(counts["clients_changed"], 1)
        self.assertEqual(counts["networks_added"], 1)
        self.assertEqual(counts["networks_removed"], 1)
        self.assertEqual(counts["networks_changed"], 1)
        self.assertEqual(counts["wlans_added"], 1)
        self.assertEqual(counts["wlans_changed"], 0)
        self.assertEqual(counts["health_changed"], 1)
        self.assertTrue(result["summary"])
        client_changes = [
            item
            for group in result["groups"]
            if group["id"] == "clients"
            for item in group["items"]
            if item["kind"] == "changed"
        ]
        self.assertIn("10.0.0.99", client_changes[0]["detail"])
        network_changes = [
            item
            for group in result["groups"]
            if group["id"] == "networks"
            for item in group["items"]
            if item["kind"] == "changed"
        ]
        self.assertTrue(
            network_changes[0]["detail"].endswith(("enabled", "disabled")),
            network_changes[0]["detail"],
        )


class RedactionTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = demo_snapshot()
        self.redacted = redact.redact_snapshot(self.snapshot)

    def test_identity_and_topology_shape_are_preserved(self):
        self.assertEqual(len(self.redacted.devices), len(self.snapshot.devices))
        self.assertEqual(len(self.redacted.clients), len(self.snapshot.clients))
        self.assertEqual(len(self.redacted.networks), len(self.snapshot.networks))
        self.assertEqual(self.redacted.site, self.snapshot.site)
        self.assertNotEqual(self.redacted.controller, self.snapshot.controller)
        original_macs = {device.mac for device in self.snapshot.devices}
        redacted_macs = {device.mac for device in self.redacted.devices}
        self.assertFalse(original_macs & redacted_macs)
        self.assertEqual(len(original_macs), len(redacted_macs))

    def test_sensitive_values_are_absent_from_every_output(self):
        # Aliases are as identifying as hostnames and must be redacted too.
        for index, client in enumerate(self.snapshot.clients):
            if client.hostname and client.ip:
                client.alias = f"Alias {index:02d}"
        self.redacted = redact.redact_snapshot(self.snapshot)
        values = redact.sensitive_values(self.snapshot)
        self.assertTrue(any(value.startswith("Alias ") for value in values))
        outputs = [
            json.dumps(facts.snapshot_facts(self.redacted)),
            report.to_html(report.build_report(self.redacted)),
            report.to_markdown(report.build_report(self.redacted)),
        ]
        graph = graph_mod.build_graph(self.redacted, graph_mod.Filters(clients="all"))
        layout.layout_graph(graph)
        outputs.append(drawio.emit_drawio(graph))
        outputs.append(preview.emit_svg(graph))
        for output in outputs:
            leaked = redact.contains_any(output, values)
            self.assertIsNone(leaked, f"{leaked!r} leaked into output")

    def test_placeholders_are_stable_across_references(self):
        by_mac = {device.mac: device for device in self.redacted.devices}
        for client in self.redacted.clients:
            if client.wired and client.switch_mac:
                self.assertIn(client.switch_mac, by_mac)
            if not client.wired and client.ap_mac:
                self.assertIn(client.ap_mac, by_mac)
        for device in self.redacted.devices:
            if device.uplink and device.uplink.parent_mac:
                self.assertIn(device.uplink.parent_mac, by_mac)


class ShareTokenTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(self._tmp.name, secret_key="share-secret")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self.store.close)

    def test_token_round_trip_and_tamper_rejection(self):
        expires = shares.expiry_from_days(7)
        token = shares.token_for(self.store, "abc123", expires)
        parsed = shares.parse_token(self.store, token)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0], "abc123")
        self.assertEqual(int(parsed[1]), int(expires))
        self.assertIsNone(shares.parse_token(self.store, token + "x"))
        self.assertIsNone(shares.parse_token(self.store, "nonsense"))
        self.assertIsNone(shares.parse_token(self.store, "abc.123"))
        self.assertFalse(self.store.verify("abc.123", "bad-signature"))

    def test_expiry_is_clamped(self):
        now = time.time()
        self.assertGreater(shares.expiry_from_days(0), now)
        self.assertLessEqual(
            shares.expiry_from_days(9999),
            now + shares.MAX_EXPIRY_DAYS * 86400 + 5,
        )

    def test_share_store_crud_and_view_counters(self):
        expires = time.time() + 3600
        record = {
            "id": "share-1",
            "controller": "default",
            "site": "default",
            "site_name": "Default",
            "label": "Handover",
            "filters": "{}",
            "redact": 1,
            "include_report": 1,
            "xml": "<xml/>",
            "svg": "<svg/>",
            "report_json": "{}",
            "revision": "rev",
            "generated_at": "2026-01-01T00:00:00+00:00",
            "created_at": time.time(),
            "created_by": None,
            "created_by_name": "admin",
            "expires_at": expires,
            "revoked": 0,
            "views": 0,
            "last_viewed_at": 0.0,
        }
        saved = self.store.create_share(record)
        self.assertEqual(saved["label"], "Handover")
        self.assertEqual(shares.public_state(saved), "active")

        self.store.record_share_view("share-1", 1234.0)
        row = self.store.get_share("share-1")
        self.assertEqual(row["views"], 1)
        self.assertEqual(row["last_viewed_at"], 1234.0)

        listed = self.store.list_shares(controller="default")
        self.assertEqual([item["id"] for item in listed], ["share-1"])

        self.assertTrue(self.store.revoke_share("share-1"))
        self.assertEqual(shares.public_state(self.store.get_share("share-1")), "revoked")

        self.assertTrue(self.store.delete_share("share-1"))
        self.assertIsNone(self.store.get_share("share-1"))

    def test_minimal_record_gets_schema_defaults(self):
        saved = self.store.create_share(
            {"id": "minimal", "created_at": time.time(), "expires_at": time.time() + 60}
        )
        self.assertEqual(saved["controller"], "")
        self.assertEqual(saved["filters"], "{}")
        self.assertEqual(saved["views"], 0)

    def test_expired_state(self):
        record = {"expires_at": time.time() - 10, "revoked": 0}
        self.assertEqual(shares.public_state(record), "expired")
        self.assertFalse(shares.is_live(record))


class HandoverPackTests(unittest.TestCase):
    def test_pack_contains_diagram_report_and_inventory(self):
        snapshot = demo_snapshot()
        graph = graph_mod.build_graph(snapshot, graph_mod.Filters(clients="wired"))
        layout.layout_graph(graph)
        xml = drawio.emit_drawio(graph)
        data = report.build_report(
            snapshot,
            branding={"company": "Acme Networks", "prepared_by": "Alex Ops"},
        )
        payload = handover.build_pack(snapshot, graph, xml, data, app_version="0.11.0")
        self.assertIsInstance(payload, bytes)
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = set(archive.namelist())
            expected = {
                "README.txt",
                "devices.csv",
                "clients.csv",
                "networks.csv",
                "wlans.csv",
                "metadata.json",
            }
            self.assertTrue(expected <= names)
            self.assertTrue(any(name.endswith("-topology.drawio") for name in names))
            self.assertTrue(any(name.endswith("-topology.svg") for name in names))
            self.assertTrue(any(name.endswith("-report.html") for name in names))
            self.assertTrue(any(name.endswith("-report.md") for name in names))

            metadata = json.loads(archive.read("metadata.json").decode("utf-8"))
            self.assertEqual(metadata["app"], "UniMapper")
            self.assertEqual(metadata["version"], "0.11.0")
            self.assertEqual(metadata["counts"]["devices"], len(snapshot.devices))
            self.assertEqual(metadata["branding"]["company"], "Acme Networks")

            devices_csv = archive.read("devices.csv").decode("utf-8-sig")
            self.assertIn("Name,MAC,Model", devices_csv)
            self.assertIn(snapshot.devices[0].name, devices_csv)

            html = next(
                archive.read(name).decode("utf-8")
                for name in names
                if name.endswith("-report.html")
            )
            self.assertIn("Acme Networks", html)
            self.assertIn("Alex Ops", html)

            readme = archive.read("README.txt").decode("utf-8")
            self.assertIn("handover pack", readme.lower())

    def test_filename_is_sanitised(self):
        snapshot = demo_snapshot()
        snapshot.site_name = "HQ / Main"
        name = handover.filename(snapshot)
        self.assertTrue(name.startswith("unimapper-HQ-Main-"))
        self.assertTrue(name.endswith(".zip"))


class BrandingTests(unittest.TestCase):
    def test_branding_reaches_report_cover_html_and_markdown(self):
        snapshot = demo_snapshot()
        data = report.build_report(
            snapshot,
            branding={"company": "Acme Networks", "prepared_by": "Alex Ops"},
        )
        self.assertEqual(data["meta"]["company"], "Acme Networks")
        self.assertEqual(data["cover"]["prepared_by"], "Alex Ops")
        self.assertIn("Acme Networks", data["cover"]["eyebrow"])
        html = report.to_html(data)
        self.assertIn("Acme Networks", html)
        self.assertIn("Prepared by", html)
        markdown = report.to_markdown(data)
        self.assertIn("**Company:** Acme Networks", markdown)
        self.assertIn("**Prepared by:** Alex Ops", markdown)

    def test_logo_local_file_becomes_data_uri(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "logo.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            source = report.logo_src(str(path))
            self.assertTrue(source.startswith("data:image/png;base64,"))
        self.assertEqual(report.logo_src(str(Path(directory) / "missing.png")), "")
        self.assertEqual(report.logo_src("https://example.test/logo.svg"), "https://example.test/logo.svg")
        self.assertEqual(report.logo_src(""), "")

    def test_report_nonce_is_applied_to_style_element(self):
        data = report.build_report(demo_snapshot())
        html = report.to_html(data, nonce="abc123")
        self.assertIn('<style nonce="abc123">', html)
        self.assertNotIn("<style>", html)


class PreflightTests(unittest.TestCase):
    def test_demo_is_ready(self):
        from app import preflight

        result = preflight.assess(
            controller=type("C", (), {"id": "default", "name": "Demo", "url": ""})(),
            status=ControllerStatus(mode="demo", authenticated=True),
            sites=[SiteInfo(id="default", name="Default")],
            snapshot=demo_snapshot(),
            icon_count=114,
        )
        self.assertTrue(result["ok"])
        statuses = {check["id"]: check["status"] for check in result["checks"]}
        self.assertEqual(statuses["mode"], "ok")
        self.assertEqual(statuses["inventory"], "ok")
        self.assertEqual(statuses["artwork"], "ok")
        self.assertEqual(result["sample"]["devices"], len(demo_snapshot().devices))

    def test_local_sign_in_and_missing_inventory_are_actionable(self):
        from app import preflight

        controller = type(
            "C",
            (),
            {
                "id": "c1",
                "name": "HQ",
                "url": "https://192.168.1.1",
                "auth_mode": "local",
            },
        )()
        result = preflight.assess(
            controller=controller,
            status=ControllerStatus(mode="local", authenticated=False),
            sites=[],
            sites_error="Sign in to the controller to list its sites.",
            snapshot_error="auth_required",
            allow_insecure_tls=True,
            icon_count=0,
            login_available=True,
        )
        self.assertFalse(result["ok"])
        checks = {check["id"]: check for check in result["checks"]}
        self.assertEqual(checks["auth"]["status"], "warn")
        self.assertEqual(checks["tls"]["status"], "warn")
        self.assertEqual(checks["sites"]["status"], "error")
        self.assertEqual(checks["inventory"]["status"], "warn")
        self.assertEqual(checks["artwork"]["status"], "info")
        self.assertEqual(checks["next"]["status"], "info")

    def test_api_key_rejection_is_an_error(self):
        from app import preflight

        controller = type(
            "C", (), {"id": "c1", "name": "HQ", "url": "https://192.168.1.1"}
        )()
        result = preflight.assess(
            controller=controller,
            status=ControllerStatus(mode="apikey", authenticated=False),
            sites=[SiteInfo(id="default", name="Default")],
            allow_insecure_tls=False,
            icon_count=3,
        )
        checks = {check["id"]: check for check in result["checks"]}
        self.assertEqual(checks["auth"]["status"], "error")
        self.assertIn("4.x", checks["mode"]["hint"])
        self.assertEqual(checks["tls"]["status"], "ok")
        self.assertFalse(result["ok"])


class VersionFactsPersistenceTests(unittest.TestCase):
    def test_saved_version_keeps_facts_for_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory, secret_key="facts-secret")
            try:
                snapshot = demo_snapshot()
                record = {
                    "id": "v1",
                    "controller": "default",
                    "site": snapshot.site,
                    "site_name": snapshot.site_name,
                    "scope": "{}",
                    "scope_label": "Whole site",
                    "name": "Before",
                    "note": "",
                    "xml": "<xml/>",
                    "facts": json.dumps(facts.snapshot_facts(snapshot)),
                    "revision": "rev-1",
                    "topology_at": snapshot.generated_at.isoformat(),
                    "created_at": time.time(),
                    "created_by": None,
                    "created_by_name": "admin",
                }
                store.save_version(record)
                row = store.get_version("v1")
                self.assertIsNotNone(row)
                self.assertTrue(json.loads(row["facts"])["devices"])
            finally:
                store.close()

    def test_legacy_version_without_facts_still_saves(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory, secret_key="facts-secret")
            try:
                snapshot = demo_snapshot()
                record = {
                    "id": "v2",
                    "controller": "default",
                    "site": snapshot.site,
                    "site_name": snapshot.site_name,
                    "scope": "{}",
                    "scope_label": "Whole site",
                    "name": "Legacy",
                    "note": "",
                    "xml": "<xml/>",
                    "revision": "rev-2",
                    "topology_at": "",
                    "created_at": time.time(),
                    "created_by": None,
                    "created_by_name": "admin",
                }
                store.save_version(record)
                self.assertEqual(store.get_version("v2")["facts"], "")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()

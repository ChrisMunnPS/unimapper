import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import drawio, pages, redact
from app.controllers.demo import AP1, demo_snapshot
from app.graph import Filters, build_graph, group_tags
from app.layout import layout_graph
from app.models import Snapshot


def demo_pages(clients="all", **kwargs):
    snapshot = demo_snapshot()
    return snapshot, pages.build_pages(snapshot, Filters(clients=clients, **kwargs))


def page_map(built):
    return {name: graph for name, graph in built}


def labels(graph):
    return {node.label for node in graph.nodes}


class ExtraPageTests(unittest.TestCase):
    def test_demo_builds_vlan_wifi_and_client_pages(self):
        _snapshot, built = demo_pages()
        self.assertEqual(
            [name for name, _graph in built],
            ["VLANs", "Wi-Fi", "Locations", "Clients"],
        )

        by_name = page_map(built)
        self.assertIn("VLAN 1", labels(by_name["VLANs"]))
        self.assertIn("VLAN 20", labels(by_name["VLANs"]))
        self.assertIn("VLAN 30", labels(by_name["VLANs"]))
        self.assertTrue(any(edge.kind == "vlan" for edge in by_name["VLANs"].edges))

        self.assertTrue({"Home", "IoT", "Guest"} <= labels(by_name["Wi-Fi"]))
        self.assertIn("AP-Lobby", labels(by_name["Wi-Fi"]))
        self.assertTrue(any(edge.kind == "wireless" for edge in by_name["Wi-Fi"].edges))

        cards = [node for node in by_name["Clients"].nodes if node.kind == "inventory"]
        self.assertEqual(len(cards), 10)
        self.assertIn("iphone-jane", {card.label for card in cards})
        self.assertIn("vault-nas", {card.label for card in cards})

        locations = by_name["Locations"]
        self.assertIn("Building · Main", labels(locations))
        self.assertIn("Rack · Core", labels(locations))
        self.assertIn("Rack · Office", labels(locations))
        self.assertEqual(locations.stats["buildings"], 1)
        self.assertEqual(locations.stats["racks"], 3)
        self.assertEqual(locations.stats["devices"], 9)

    def test_multi_page_drawio_uses_unique_page_ids(self):
        snapshot, built = demo_pages()
        graph = build_graph(snapshot, Filters(clients="all"))
        layout_graph(graph)
        xml = drawio.emit_drawio_pages([("Topology", graph), *built])
        root = ET.fromstring(xml)
        diagrams = root.findall("diagram")
        self.assertEqual(
            [diagram.get("name") for diagram in diagrams],
            ["Topology", "VLANs", "Wi-Fi", "Locations", "Clients"],
        )
        ids = [diagram.get("id") for diagram in diagrams]
        self.assertEqual(len(ids), len(set(ids)))
        # Each page owns its own graph model and root cells.
        for diagram in diagrams:
            self.assertIsNotNone(diagram.find("mxGraphModel/root"))

    def test_pages_follow_device_exclusions(self):
        _snapshot, built = demo_pages(exclude_devices=[AP1])
        by_name = page_map(built)
        self.assertNotIn("AP-Lobby", labels(by_name["Wi-Fi"]))
        self.assertNotIn(
            "iphone-jane", {node.label for node in by_name["Clients"].nodes}
        )
        self.assertNotIn(
            "ipad-kitchen", {node.label for node in by_name["Clients"].nodes}
        )
        self.assertNotIn("AP-Lobby", labels(by_name["Locations"]))

    def test_clients_page_ignores_max_clients_limit(self):
        _snapshot, built = demo_pages(max_clients=1)
        by_name = page_map(built)
        cards = [node for node in by_name["Clients"].nodes if node.kind == "inventory"]
        self.assertEqual(len(cards), 10)

    def test_devices_only_scope_skips_client_inventory(self):
        _snapshot, built = demo_pages(clients="none")
        names = [name for name, _graph in built]
        self.assertNotIn("Clients", names)
        # VLAN and Wi-Fi pages still come from controller configuration.
        self.assertIn("VLANs", names)
        self.assertIn("Wi-Fi", names)

    def test_empty_snapshot_builds_no_pages(self):
        self.assertEqual(pages.build_pages(Snapshot(site="empty", site_name="Empty")), [])

    def test_locations_page_requires_location_tags(self):
        snapshot = demo_snapshot()
        for device in snapshot.devices:
            device.tags = []
        built = pages.build_pages(snapshot, Filters(clients="all"))
        self.assertNotIn("Locations", page_map(built))

    def test_location_tag_conventions(self):
        self.assertEqual(
            group_tags(["building:HQ", "rack/R12", "bldg: Annexe", "core", "rack:"]),
            [("building", "Annexe"), ("building", "HQ"), ("rack", "R12")],
        )

    def test_wifi_edges_carry_client_counts(self):
        snapshot, built = demo_pages()
        by_name = page_map(built)
        wifi = by_name["Wi-Fi"]
        nodes = {node.id: node for node in wifi.nodes}
        home = next(node for node in wifi.nodes if node.label == "Home")
        lobby = next(node for node in wifi.nodes if node.label == "AP-Lobby")
        edge = next(
            edge
            for edge in wifi.edges
            if edge.source == home.id and edge.target == lobby.id
        )
        self.assertEqual(edge.label, "2 clients")
        self.assertTrue(edge.meta.get("horizontal"))
        self.assertIn(lobby.id, nodes)

    def test_redacted_pages_have_no_addresses(self):
        snapshot = redact.redact_snapshot(demo_snapshot(), controller="hidden")
        built = pages.build_pages(snapshot, Filters(clients="all"))
        xml = drawio.emit_drawio_pages(built)
        for secret in ("10.0.0.", "10.0.20.", "203.0.113.42", "74:ac:b9", "00:11:22"):
            self.assertNotIn(secret, xml)

    def test_overflow_clients_collapse_into_attachment_cards(self):
        snapshot = demo_snapshot()
        graph = build_graph(snapshot, Filters(clients="all", max_clients=2))
        aggregates = [node for node in graph.nodes if node.meta.get("aggregate")]
        self.assertTrue(aggregates)
        self.assertEqual(graph.stats["auto_aggregated"], 8)
        self.assertEqual(graph.stats["hidden_by_limit"], 0)
        self.assertEqual(
            sum(int(node.meta.get("count", 0)) for node in aggregates) + 2,
            graph.stats["clients"],
        )
        self.assertTrue(
            any("grouped into" in warning for warning in graph.warnings),
            graph.warnings,
        )
        for node in aggregates:
            self.assertRegex(node.label, r"^\d+ clients?$")


if __name__ == "__main__":
    unittest.main()

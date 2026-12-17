import copy
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import drawio, pages, preview, redact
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
            ["VLANs", "VLAN 1", "VLAN 20", "VLAN 30", "Wi-Fi", "Locations", "Clients"],
        )
        self.assertLessEqual(
            sum(1 for name, _graph in built if name.startswith("VLAN ")),
            pages.MAX_VLAN_PAGES,
        )

        by_name = page_map(built)
        self.assertIn("VLAN 1", labels(by_name["VLANs"]))
        self.assertIn("VLAN 20", labels(by_name["VLANs"]))
        self.assertIn("VLAN 30", labels(by_name["VLANs"]))
        self.assertTrue(any(edge.kind == "vlan" for edge in by_name["VLANs"].edges))

        vlan20 = by_name["VLAN 20"]
        self.assertIn("VLAN 20", labels(vlan20))
        self.assertTrue({"IoT", "printer-hall", "cam-front", "thermostat", "roborock"} <= labels(vlan20))
        self.assertEqual(vlan20.stats["clients"], 4)
        self.assertEqual(vlan20.stats["ssids"], 1)
        self.assertTrue({edge.kind for edge in vlan20.edges} >= {"vlan", "wireless", "client"})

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
            [
                "Topology",
                "VLANs",
                "VLAN 1",
                "VLAN 20",
                "VLAN 30",
                "Wi-Fi",
                "Locations",
                "Clients",
            ],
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

    def test_vlan_page_caps_clients_and_summarises_the_rest(self):
        snapshot = demo_snapshot()
        template = next(client for client in snapshot.clients if client.vlan == 20)
        for index in range(30):
            extra = copy.deepcopy(template)
            extra.mac = f"aa:bb:cc:00:{index:02x}:01"
            extra.ip = f"10.0.20.{100 + index}"
            extra.hostname = f"iot-{index}"
            snapshot.clients.append(extra)
        built = pages.build_pages(snapshot, Filters(clients="all"))
        page = page_map(built)["VLAN 20"]
        cards = [
            node
            for node in page.nodes
            if node.kind == "inventory" and not node.meta.get("aggregate")
        ]
        self.assertEqual(len(cards), pages.MAX_VLAN_CLIENTS)
        more = [node for node in page.nodes if node.meta.get("aggregate")]
        self.assertEqual(len(more), 1)
        self.assertEqual(
            more[0].meta["count"], page.stats["clients"] - pages.MAX_VLAN_CLIENTS
        )

    def test_vlan_pages_follow_client_filters(self):
        _snapshot, built = demo_pages(clients="wired")
        page = page_map(built)["VLAN 20"]
        cards = [node for node in page.nodes if node.kind == "inventory"]
        self.assertTrue(cards)
        self.assertTrue(all(node.meta.get("wired") for node in cards))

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

    def test_pages_prefer_alias_to_stale_hostname(self):
        snapshot = demo_snapshot()
        client = next(c for c in snapshot.clients if c.vlan == 20 and c.hostname)
        stale = client.hostname
        client.alias = "Lobby Sensor"
        built = page_map(pages.build_pages(snapshot, Filters(clients="all")))
        vlan_labels = {
            node.label for node in built["VLAN 20"].nodes if node.kind == "inventory"
        }
        self.assertIn("Lobby Sensor", vlan_labels)
        self.assertNotIn(stale, vlan_labels)
        client_labels = {
            node.label for node in built["Clients"].nodes if node.kind == "inventory"
        }
        self.assertIn("Lobby Sensor", client_labels)
        self.assertNotIn(stale, client_labels)

    def test_locations_nest_devices_in_racks_in_buildings(self):
        locations = page_map(demo_pages()[1])["Locations"]
        by_id = {node.id: node for node in locations.nodes}
        building = next(node for node in locations.nodes if node.kind == "building")
        racks = [node for node in locations.nodes if node.kind == "rack"]
        self.assertEqual(len(racks), 3)

        order = {node.id: index for index, node in enumerate(locations.nodes)}
        self.assertEqual(racks[0].parent, building.id)
        self.assertLess(order[building.id], order[racks[0].id])
        for rack in racks:
            self.assertEqual(rack.parent, building.id)
            self.assertGreaterEqual(rack.x, building.x)
            self.assertGreaterEqual(rack.y, building.y)
            self.assertLessEqual(rack.right, building.right + 0.01)
            self.assertLessEqual(rack.bottom, building.bottom + 0.01)

        cards = [node for node in locations.nodes if node.id.startswith("n:dev:")]
        self.assertEqual(len(cards), 9)
        rack_ids = {rack.id for rack in racks}
        for card in cards:
            self.assertIn(card.parent, rack_ids)
            self.assertLess(order[card.parent], order[card.id])
            rack = by_id[card.parent]
            self.assertGreaterEqual(card.x, rack.x)
            self.assertGreaterEqual(card.y, rack.y)
            self.assertLessEqual(card.right, rack.right + 0.01)
            self.assertLessEqual(card.bottom, rack.bottom + 0.01)

        # Containers paint first in the SVG preview so cards stay on top.
        svg = preview.emit_svg(locations)
        self.assertIn("Building · Main", svg)
        self.assertIn("Rack · Core", svg)
        self.assertLess(svg.index("Building · Main"), svg.index("Rack · Core"))

    def test_location_containers_use_parent_relative_drawio_geometry(self):
        locations = page_map(demo_pages()[1])["Locations"]
        root = ET.fromstring(drawio.emit_drawio(locations, "Locations"))
        objects = {}
        for obj in root.iter("UserObject"):
            cell = obj.find("mxCell")
            if cell is not None:
                objects[obj.get("id")] = (cell, cell.find("mxGeometry"))

        building = next(node for node in locations.nodes if node.kind == "building")
        racks = [node for node in locations.nodes if node.kind == "rack"]
        building_cell, building_geo = objects[building.id]
        self.assertIn("container=1", building_cell.get("style"))
        self.assertEqual(building_cell.get("parent"), "1")
        for rack in racks:
            cell, geo = objects[rack.id]
            self.assertEqual(cell.get("parent"), building.id)
            self.assertIn("container=1", cell.get("style"))
            self.assertAlmostEqual(
                float(geo.get("x")), rack.x - building.x, delta=0.02
            )
            self.assertAlmostEqual(
                float(geo.get("y")), rack.y - building.y, delta=0.02
            )
            self.assertGreaterEqual(float(geo.get("x")), 0)
            self.assertGreaterEqual(float(geo.get("y")), 0)
            self.assertLessEqual(
                float(geo.get("x")) + float(geo.get("width")),
                float(building_geo.get("width")) + 0.05,
            )
            self.assertLessEqual(
                float(geo.get("y")) + float(geo.get("height")),
                float(building_geo.get("height")) + 0.05,
            )

        rack_ids = {rack.id for rack in racks}
        for node in locations.nodes:
            if not node.id.startswith("n:dev:"):
                continue
            cell, geo = objects[node.id]
            self.assertIn(cell.get("parent"), rack_ids)
            a_rack = next(rack for rack in racks if rack.id == cell.get("parent"))
            self.assertAlmostEqual(
                float(geo.get("x")), node.x - a_rack.x, delta=0.02
            )
            self.assertAlmostEqual(
                float(geo.get("y")), node.y - a_rack.y, delta=0.02
            )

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

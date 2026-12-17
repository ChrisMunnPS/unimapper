import copy
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.collect import client_from_integration
from app.controllers.demo import demo_snapshot
from app.drawio import emit_drawio
from app.graph import INTERNET_ID, Filters, build_graph
from app.layout import _count_inversions, layout_graph
from app.models import Edge, Graph, LldpNeighbor, Node
from app.preview import emit_svg


def build(clients="all", **kwargs):
    graph = build_graph(demo_snapshot(), Filters(clients=clients, **kwargs))
    layout_graph(graph)
    return graph


def layered_crossings(graph):
    """Count crossings between adjacent layout rows."""
    rows = {}
    for node in graph.nodes:
        rows.setdefault(round(node.y, 2), []).append(node)
    position = {}
    for y, row in rows.items():
        row.sort(key=lambda node: node.x)
        for index, node in enumerate(row):
            position[node.id] = index
    by_row = {node.id: round(node.y, 2) for node in graph.nodes}
    total = 0
    ordered = sorted(rows)
    for upper, lower in zip(ordered, ordered[1:]):
        segments = sorted(
            (position[edge.source], position[edge.target])
            for edge in graph.edges
            if {by_row[edge.source], by_row[edge.target]} == {upper, lower}
        )
        total += _count_inversions([target for _source, target in segments])
    return total


class GraphTests(unittest.TestCase):
    def test_full_graph_has_expected_nodes_and_unique_ids(self):
        graph = build()
        ids = [n.id for n in graph.nodes]
        self.assertEqual(len(ids), len(set(ids)))
        kinds = {n.kind for n in graph.nodes}
        self.assertTrue({"internet", "gateway", "switch", "ap", "client", "unmanaged"} <= kinds)
        self.assertIn(INTERNET_ID, ids)
        self.assertEqual(graph.stats["clients"], 10)

    def test_devices_only_filter(self):
        graph = build(clients="none")
        self.assertFalse([n for n in graph.nodes if n.kind == "client"])

    def test_hide_offline(self):
        snapshot = demo_snapshot()
        snapshot.devices[1].state = 0  # SW-Core
        graph = build_graph(snapshot, Filters(clients="none", hide_offline=True))
        self.assertNotIn("n:dev:74-ac-b9-10-00-10", {n.id for n in graph.nodes})

    def test_focus_keeps_path_and_descendants(self):
        graph = build(focus="AP-Lobby")
        labels = {n.label for n in graph.nodes}
        self.assertTrue({"Internet", "UDM-Pro", "SW-Core", "AP-Lobby", "iphone-jane"} <= labels)
        self.assertNotIn("AP-Guest", labels)
        self.assertNotIn("cam-front", labels)

    def test_focus_matches_alias_and_dhcp_hostname(self):
        snapshot = demo_snapshot()
        client = next(c for c in snapshot.clients if c.hostname and c.wired)
        client.alias = "Studio Mac Alias"

        by_alias = build_graph(snapshot, Filters(clients="all", focus="Studio Mac Alias"))
        self.assertIn("Studio Mac Alias", {node.label for node in by_alias.nodes})
        self.assertFalse(any("did not match" in warning for warning in by_alias.warnings))

        by_hostname = build_graph(snapshot, Filters(clients="all", focus=client.hostname))
        self.assertIn("Studio Mac Alias", {node.label for node in by_hostname.nodes})
        self.assertFalse(
            any("did not match" in warning for warning in by_hostname.warnings)
        )

    def test_labels_none_removes_edge_labels(self):
        graph = build(labels="none")
        self.assertTrue(all(e.label == "" for e in graph.edges))

    def test_ports_move_to_device_and_client_cards(self):
        graph = build(clients="wired")
        nodes = {node.label: node for node in graph.nodes}
        self.assertEqual(nodes["SW-Core"].sublabel, "10.0.0.2 · Port 1")
        self.assertEqual(nodes["AP-Lobby"].sublabel, "10.0.0.4 · Port 1")
        self.assertEqual(nodes["cam-front"].sublabel, "10.0.20.21 · Port 2")
        self.assertTrue(
            all("Port " not in edge.label for edge in graph.edges if edge.kind != "lldp")
        )

    def test_ports_can_stay_on_edge_labels(self):
        graph = build(clients="wired", ports_on_devices=False)
        nodes = {node.label: node for node in graph.nodes}
        self.assertEqual(nodes["SW-Core"].sublabel, "10.0.0.2")
        self.assertTrue(any("Port " in edge.label for edge in graph.edges))

    def test_duplicate_hostnames_are_disambiguated(self):
        snapshot = demo_snapshot()
        first = next(c for c in snapshot.clients if c.hostname and c.ip and c.wired)
        second = copy.deepcopy(first)
        second.mac = "aa:bb:cc:dd:ee:ff"
        second.ip = "10.0.0.250"
        snapshot.clients.append(second)

        graph = build_graph(snapshot, Filters(clients="all"))
        labels = {node.label for node in graph.nodes}
        self.assertIn(f"{first.hostname} ({first.ip.rsplit('.', 1)[-1]})", labels)
        self.assertIn(f"{first.hostname} (250)", labels)
        self.assertTrue(
            any("hostname" in warning and "stale" in warning for warning in graph.warnings),
            graph.warnings,
        )

    def test_alias_wins_over_a_stale_hostname(self):
        snapshot = demo_snapshot()
        first = next(c for c in snapshot.clients if c.hostname and c.ip and c.wired)
        second = copy.deepcopy(first)
        second.mac = "aa:bb:cc:dd:ee:ff"
        second.ip = "10.0.0.250"
        # Both report the same stale DHCP hostname, but each has its own alias.
        first.hostname = second.hostname = "wazuh"
        first.alias = "Sky Q Top Box"
        second.alias = "configarr"
        snapshot.clients.append(second)

        graph = build_graph(snapshot, Filters(clients="all"))
        labels = {node.label for node in graph.nodes}
        self.assertIn("Sky Q Top Box", labels)
        self.assertIn("configarr", labels)
        self.assertNotIn("wazuh", labels)
        self.assertFalse(any("hostname" in warning for warning in graph.warnings))

    def test_alias_only_client_uses_alias(self):
        snapshot = demo_snapshot()
        client = next(c for c in snapshot.clients if c.hostname and c.ip)
        client.alias = "Studio NAS"
        graph = build_graph(snapshot, Filters(clients="all"))
        labels = {node.label for node in graph.nodes}
        self.assertIn("Studio NAS", labels)
        self.assertNotIn(client.hostname, labels)

    def test_device_tooltips_include_health(self):
        graph = build(clients="none")
        node = next(item for item in graph.nodes if item.label == "SW-Core")
        self.assertEqual(node.meta["cpu"], 14.0)
        self.assertEqual(node.meta["poe_budget"], 95.0)
        xml = emit_drawio(graph)
        self.assertIn("14% cpu / 44% ram", xml)
        self.assertIn("58°C", xml)
        self.assertIn("update 7.1.5", xml)
        self.assertIn("poe 32/95W", xml)

    def test_device_uplinks_use_the_parent_port(self):
        graph = build(clients="none")
        nodes = {node.label: node for node in graph.nodes}
        edges = {(edge.source, edge.target): edge for edge in graph.edges}
        switch_edge = edges[(nodes["UDM-Pro"].id, nodes["SW-Core"].id)]
        self.assertEqual(switch_edge.source_port, 1)
        self.assertEqual(switch_edge.target_port, 1)
        ap_edge = edges[(nodes["SW-Core"].id, nodes["AP-Lobby"].id)]
        self.assertEqual(ap_edge.source_port, 5)
        self.assertEqual(ap_edge.target_port, 1)

    def test_uplink_falls_back_to_parent_lldp_port(self):
        snapshot = demo_snapshot()
        parent = next(device for device in snapshot.devices if device.name == "SW-Core")
        child = next(device for device in snapshot.devices if device.name == "AP-Lobby")
        child.uplink.remote_port = None
        parent.lldp.append(
            LldpNeighbor(mac=child.mac, name=child.name, port="gi7", local_port=7)
        )
        graph = build_graph(snapshot, Filters(clients="none"))
        nodes = {node.label: node for node in graph.nodes}
        edges = {(edge.source, edge.target): edge for edge in graph.edges}
        ap_edge = edges[(nodes["SW-Core"].id, nodes["AP-Lobby"].id)]
        self.assertEqual(ap_edge.source_port, 7)


class LayoutTests(unittest.TestCase):
    def test_no_overlap_within_a_layer(self):
        graph = build()
        layers = {}
        for node in graph.nodes:
            layers.setdefault(round(node.y, 2), []).append(node)
        for row in layers.values():
            row.sort(key=lambda n: n.x)
            for left, right in zip(row, row[1:]):
                self.assertLessEqual(left.right, right.x + 0.01, f"{left.id} overlaps {right.id}")

    def test_parents_are_above_children(self):
        graph = build()
        by_id = {n.id: n for n in graph.nodes}
        for edge in graph.edges:
            source, target = by_id[edge.source], by_id[edge.target]
            self.assertLess(source.y, target.y, f"{edge.id} is not top-down")

    def test_wide_branches_wrap_into_rows(self):
        wide = build()
        narrow = build_graph(demo_snapshot(), Filters(clients="all"))
        layout_graph(narrow, max_width=700)
        self.assertLess(narrow.width, wide.width)
        self.assertGreater(narrow.height, wide.height)
        for node in narrow.nodes:
            self.assertIsNotNone(node.x)
            self.assertIsNotNone(node.y)

    def test_inversion_count_handles_crossings_and_ties(self):
        self.assertEqual(_count_inversions([]), 0)
        self.assertEqual(_count_inversions([1, 2, 3]), 0)
        self.assertEqual(_count_inversions([3, 1, 2]), 2)
        self.assertEqual(_count_inversions([2, 1, 2, 1]), 3)

    def test_cross_links_keep_a_low_crossing_count(self):
        nodes = [Node(id="internet", kind="internet", label="Internet", width=130, height=62)]
        edges = []
        for switch_index in range(3):
            switch_id = f"switch-{switch_index}"
            nodes.append(Node(id=switch_id, kind="switch", label=f"SW {switch_index}", width=140, height=50))
            edges.append(
                Edge(
                    id=f"uplink-{switch_index}",
                    source="internet",
                    target=switch_id,
                    kind="copper",
                    source_port=switch_index + 1,
                )
            )
            for client_index in range(4):
                client_id = f"client-{switch_index}-{client_index}"
                nodes.append(Node(id=client_id, kind="client", label=f"client {switch_index}-{client_index}", width=120, height=32))
                edges.append(
                    Edge(
                        id=f"link-{client_id}",
                        source=switch_id,
                        target=client_id,
                        kind="client",
                        source_port=client_index + 1,
                    )
                )
        # A single cross-link pulls one branch sideways. The port order alone
        # leaves six crossings; the minimisation passes remove two of them.
        edges.append(Edge(id="cross", source="switch-2", target="client-0-1", kind="lldp"))

        graph = Graph(title="crossings", nodes=nodes, edges=edges)
        layout_graph(graph, max_width=100000)

        by_id = {node.id: node for node in graph.nodes}
        self.assertTrue(
            all(by_id[edge.source].y < by_id[edge.target].y for edge in graph.edges),
            "every link should still run top-down",
        )
        self.assertLessEqual(layered_crossings(graph), 4)

    def test_layout_is_deterministic(self):
        first = build()
        second = build()
        coordinates = lambda graph: [(node.id, round(node.x, 3), round(node.y, 3)) for node in graph.nodes]
        self.assertEqual(coordinates(first), coordinates(second))


class DrawioTests(unittest.TestCase):
    def test_document_is_valid_and_edges_resolve(self):
        graph = build()
        xml = emit_drawio(graph)
        root = ET.fromstring(xml)
        self.assertEqual(root.tag, "mxfile")
        diagram = root.find("diagram")
        self.assertIsNotNone(diagram)
        model = diagram.find("mxGraphModel")
        self.assertIsNotNone(model)
        cells = model.findall(".//mxCell")
        ids = [cell.get("id") for cell in cells if cell.get("id")]
        self.assertEqual(len(ids), len(set(ids)))
        all_ids = set(ids) | {obj.get("id") for obj in model.iter("UserObject") if obj.get("id")}
        edges = [cell for cell in cells if cell.get("edge") == "1" and cell.get("source")]
        self.assertTrue(edges)
        for edge in edges:
            self.assertIn(edge.get("source"), all_ids)
            self.assertIn(edge.get("target"), all_ids)

    def test_edges_are_painted_behind_cards(self):
        root = ET.fromstring(emit_drawio(build()))
        order = [
            "edge" if cell.get("edge") == "1" else "node"
            for cell in root.iter("mxCell")
            if (cell.get("edge") == "1" or cell.get("vertex") == "1")
            and not (cell.get("id") or "").startswith("legend:")
        ]
        self.assertIn("edge", order)
        self.assertLess(order.index("edge"), order.index("node"))
        self.assertNotIn("edge", order[order.index("node") :])

    def test_port_cells_are_parented_to_devices(self):
        graph = build()
        root = ET.fromstring(emit_drawio(graph))
        parents = {cell.get("parent") for cell in root.iter("mxCell")}
        self.assertIn("n:dev:74-ac-b9-10-00-10", parents)

    def test_child_geometry_is_relative_to_parent(self):
        graph = build()
        root = ET.fromstring(emit_drawio(graph))
        geoms = {}
        for obj in root.iter("UserObject"):
            geo = obj.find("mxCell/mxGeometry")
            if obj.get("id") and geo is not None:
                geoms[obj.get("id")] = geo
        for cell in root.iter("mxCell"):
            geo = cell.find("mxGeometry")
            if cell.get("id") and geo is not None:
                geoms[cell.get("id")] = geo
        checked = 0
        for cell in root.iter("mxCell"):
            parent = cell.get("parent") or ""
            geo = cell.find("mxGeometry")
            if cell.get("vertex") == "1" and geo is not None and parent in geoms:
                parent_geo = geoms[parent]
                checked += 1
                self.assertGreaterEqual(float(geo.get("x")), 0)
                self.assertGreaterEqual(float(geo.get("y")), 0)
                self.assertLessEqual(float(geo.get("x")), float(parent_geo.get("width")))
                self.assertLessEqual(float(geo.get("y")), float(parent_geo.get("height")))
        self.assertGreater(checked, 10)

    def test_card_labels_include_port_numbers(self):
        graph = build(clients="wired")
        nodes = {node.label: node for node in graph.nodes}
        labels = {
            obj.get("id"): (obj.get("label") or "")
            for obj in ET.fromstring(emit_drawio(graph)).iter("UserObject")
        }
        self.assertIn("10.0.0.2 · Port 1", labels[nodes["SW-Core"].id])
        self.assertIn("10.0.20.21 · Port 2", labels[nodes["cam-front"].id])

    def test_edge_labels_have_a_clearance_offset(self):
        # The white label plate is only useful if the label is moved off the
        # link line. draw.io applies mxPoint[@as=offset] perpendicular to the
        # edge geometry, so every labelled edge must carry a non-zero offset.
        graph = build()
        root = ET.fromstring(emit_drawio(graph))
        labelled = 0
        for cell in root.iter("mxCell"):
            if cell.get("edge") != "1" or not cell.get("value"):
                continue
            labelled += 1
            self.assertIn("labelBackgroundColor=#ffffff", cell.get("style") or "")
            point = cell.find("mxGeometry/mxPoint[@as='offset']")
            self.assertIsNotNone(point, cell.get("id"))
            self.assertTrue(
                abs(float(point.get("x"))) > 0 or abs(float(point.get("y"))) > 0,
                cell.get("id"),
            )
        self.assertGreater(labelled, 0)


class CollectTests(unittest.TestCase):
    def test_integration_client_online_status_is_honoured(self):
        self.assertFalse(
            client_from_integration({"mac": "aa", "status": "OFFLINE"}).online
        )
        self.assertFalse(
            client_from_integration({"mac": "aa", "connected": False}).online
        )
        self.assertTrue(
            client_from_integration({"mac": "aa", "online": True}).online
        )
        # Unknown shape keeps the previous behaviour: active by default.
        self.assertTrue(client_from_integration({"mac": "aa"}).online)


class PreviewTests(unittest.TestCase):
    def test_svg_renders(self):
        graph = build()
        svg = emit_svg(graph)
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("AP-Lobby", svg)
        self.assertIn("10.0.0.4 · Port 1", svg)
        self.assertIn("</svg>", svg)

    def test_svg_dark_theme_uses_dark_canvas(self):
        graph = build()
        light = emit_svg(graph)
        dark = emit_svg(graph, theme="dark")
        self.assertIn('fill="#ffffff"', light)
        self.assertIn('fill="#0b1220"', dark)
        self.assertNotEqual(light, dark)

    def test_edge_labels_sit_on_a_background_plate(self):
        graph = build()
        svg = emit_svg(graph)
        labelled = sum(1 for edge in graph.edges if edge.label)
        self.assertGreater(labelled, 0)
        self.assertEqual(svg.count('fill-opacity="0.94"'), labelled)

    def test_straight_uplink_label_is_beside_the_line(self):
        graph = Graph(
            title="straight",
            nodes=[
                Node(id="a", kind="switch", label="A", width=120, height=40, x=100, y=100),
                Node(id="b", kind="client", label="B", width=120, height=40, x=100, y=300),
            ],
            edges=[Edge(id="e", source="a", target="b", kind="copper", label="1G")],
        )
        svg = emit_svg(graph)
        # A straight vertical run has no horizontal segment to sit under, so
        # the label is anchored to the right of the line instead of over it.
        self.assertIn('text-anchor="start"', svg)
        self.assertIn(">1G</text>", svg)


if __name__ == "__main__":
    unittest.main()

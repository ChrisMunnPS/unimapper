import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.controllers.demo import AP1, SW_A, SW_FLEX, demo_snapshot
from app.drawio import emit_drawio
from app.graph import Filters, build_graph, canonical_mac
from app.layout import layout_graph
from app.models import Client
from app.preview import emit_svg
from app.topology import filter_options
from app.versions import scope_key, scope_label


def build(**kwargs):
    graph = build_graph(demo_snapshot(), Filters(**kwargs))
    layout_graph(graph)
    return graph


class DeviceAndPortFilterTests(unittest.TestCase):
    def test_hiding_a_device_also_removes_its_clients(self):
        graph = build(clients="all", exclude_devices=[AP1])
        labels = {node.label for node in graph.nodes}
        self.assertNotIn("AP-Lobby", labels)
        self.assertNotIn("iphone-jane", labels)
        self.assertIn("AP-Guest", labels)
        self.assertEqual(graph.stats["hidden_devices"], 1)

    def test_device_macs_are_normalised(self):
        self.assertEqual(canonical_mac("74-AC-B9-10-00-25"), SW_FLEX)
        self.assertEqual(canonical_mac("74acb9100025"), SW_FLEX)
        graph = build(clients="none", exclude_devices=["74-AC-B9-10-00-25"])
        self.assertNotIn(f"n:dev:{SW_FLEX.replace(':', '-')}", {n.id for n in graph.nodes})

    def test_hide_port_removes_attached_clients(self):
        graph = build(clients="wired", hide_ports=[f"{SW_A}:20"])
        labels = {node.label for node in graph.nodes}
        self.assertNotIn("vault-nas", labels)
        self.assertIn("studio-mac", labels)
        self.assertEqual(graph.stats["hidden_by_port"], 1)

    def test_collapse_port_replaces_clients_with_one_card(self):
        snapshot = demo_snapshot()
        for index in range(3):
            snapshot.clients.append(
                Client(
                    mac=f"00:11:22:33:55:{index:02x}",
                    hostname=f"lxc-{index}",
                    ip=f"10.0.0.{70 + index}",
                    wired=True,
                    switch_mac=SW_A,
                    switch_port=20,
                    vlan=1,
                )
            )
        graph = build_graph(
            snapshot,
            Filters(clients="wired", collapse_ports=[f"{SW_A}:20"]),
        )
        layout_graph(graph)

        aggregates = [node for node in graph.nodes if node.meta.get("aggregate")]
        self.assertEqual(len(aggregates), 1)
        card = aggregates[0]
        self.assertEqual(card.label, "4 clients")
        self.assertEqual(card.meta["count"], 4)
        self.assertIn("Port 20", card.sublabel)
        self.assertNotIn("vault-nas", {node.label for node in graph.nodes})
        self.assertEqual(graph.stats["collapsed_groups"], 1)
        self.assertEqual(graph.stats["collapsed_clients"], 4)
        self.assertEqual(graph.stats["client_cards"], 4)
        self.assertEqual(
            next(edge for edge in graph.edges if edge.target == card.id).source,
            f"n:dev:{SW_A.replace(':', '-')}",
        )

    def test_hide_wins_over_collapse(self):
        filters = Filters(
            hide_ports=[f"{SW_A}:20"], collapse_ports=[f"{SW_A}:20"]
        ).normalised()
        self.assertEqual(filters.collapse_ports, [])

    def test_port_and_device_filters_change_scope(self):
        base = Filters()
        hidden = Filters(exclude_devices=[AP1], hide_ports=[f"{SW_A}:20"])
        collapsed = Filters(collapse_ports=[f"{SW_A}:20"])
        self.assertNotEqual(scope_key(base), scope_key(hidden))
        self.assertNotEqual(scope_key(hidden), scope_key(collapsed))
        self.assertIn("device(s) hidden", scope_label(hidden))
        self.assertIn("collapsed", scope_label(collapsed))
        reordered = Filters(
            exclude_devices=[AP1], hide_ports=[f"{SW_A}:20"]
        )
        self.assertEqual(scope_key(hidden), scope_key(reordered))

    def test_summary_stats_expose_family_and_client_mix(self):
        graph = build(clients="all")
        stats = graph.stats
        self.assertEqual(stats["devices"], 9)
        self.assertEqual(
            sum(stats["by_family"].values()),
            stats["devices"],
        )
        self.assertEqual(
            stats["wired_clients"] + stats["wireless_clients"], stats["clients"]
        )
        self.assertEqual(stats["client_cards"], stats["clients"])


class TopologyOptionsTests(unittest.TestCase):
    def test_ports_carry_client_counts_and_samples(self):
        data = filter_options(demo_snapshot())
        switch = next(item for item in data["devices"] if item["mac"] == SW_A)
        port = next(item for item in switch["ports"] if item["idx"] == 20)
        self.assertEqual(port["clients"], 1)
        self.assertEqual(port["samples"], ["vault-nas"])
        self.assertEqual(switch["clients"], 2)

    def test_wireless_clients_are_counted_per_ap(self):
        data = filter_options(demo_snapshot())
        ap = next(item for item in data["devices"] if item["mac"] == AP1)
        self.assertEqual(ap["wireless_clients"], 2)
        self.assertEqual(ap["parent"], SW_A)


class LegendTests(unittest.TestCase):
    def test_drawio_has_legend_when_enabled(self):
        graph = build(clients="none", legend=True)
        root = ET.fromstring(emit_drawio(graph))
        ids = {cell.get("id") for cell in root.iter("mxCell")}
        self.assertIn("legend:box", ids)
        self.assertIn("legend:port:poe", ids)
        model = root.find(".//mxGraphModel")
        self.assertGreater(int(model.get("pageHeight")), int(graph.height))

    def test_drawio_omits_legend_when_disabled(self):
        graph = build(clients="none", legend=False)
        xml = emit_drawio(graph)
        self.assertNotIn("legend:box", xml)

    def test_svg_has_legend_when_enabled(self):
        graph = build(clients="none", legend=True)
        svg = emit_svg(graph)
        self.assertIn(">Legend<", svg)
        self.assertIn("LLDP / unmanaged", svg)
        self.assertNotIn(">Legend<", emit_svg(build(clients="none", legend=False)))


if __name__ == "__main__":
    unittest.main()

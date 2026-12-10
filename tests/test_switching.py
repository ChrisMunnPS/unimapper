import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import collect, panels, versions
from app.controllers.demo import SW_A, SW_B, UDM, demo_snapshot
from app.drawio import emit_drawio
from app.graph import Filters, build_graph
from app.layout import layout_graph
from app.models import Device, Network, Port, Snapshot
from app.preview import emit_svg
from app.report import _ports_label
from app.topology import filter_options


def build(**kwargs):
    graph = build_graph(demo_snapshot(), Filters(**kwargs))
    layout_graph(graph)
    return graph


class CollectSwitchingTests(unittest.TestCase):
    def test_legacy_ports_capture_profiles_trunks_stp_lag_and_disabled(self):
        raw = {
            "mac": "AA:BB:CC:00:00:10",
            "name": "SW-Test",
            "model": "USL24P",
            "type": "usw",
            "state": 1,
            "port_table": [
                {
                    "port_idx": 1,
                    "up": True,
                    "speed": 1000,
                    "media": "GE",
                    "native_networkconf_id": "net-iot",
                    "tagged_networkconf_ids": ["net-default", "net-iot"],
                    "portconf_id": "pc-trunk",
                    "stp_state": "4",
                    "op_mode": "aggregate",
                    "aggregate_members": [2],
                },
                {
                    "port_idx": 2,
                    "up": True,
                    "speed": 1000,
                    "media": "GE",
                    "stp_state": "1",
                },
                {
                    "port_idx": 3,
                    "up": False,
                    "disabled": True,
                    "portconf_id": "pc-disabled",
                },
            ],
            "uplink": {
                "uplink_mac": "AA:BB:CC:00:00:01",
                "uplink_remote_port": 9,
                "port_idx": 1,
            },
        }
        nets = {
            "net-default": Network(id="net-default", name="Default", vlan=10),
            "net-iot": Network(id="net-iot", name="IoT", vlan=20),
        }
        profiles = {"pc-trunk": "Trunk-All", "pc-disabled": "Disabled"}
        device = collect.device_from_legacy(raw, nets, profiles)

        port1 = device.ports[0]
        self.assertEqual(port1.profile, "Trunk-All")
        self.assertEqual(port1.vlan, 20)
        self.assertEqual(port1.tagged_vlans, [10, 20])
        self.assertEqual(port1.stp_state, "forwarding")
        self.assertEqual(port1.lag, "LAG-1")
        self.assertEqual(device.ports[1].lag, "LAG-1")
        self.assertEqual(device.ports[1].stp_state, "blocking")
        self.assertTrue(device.ports[2].disabled)
        self.assertEqual(device.ports[2].profile, "Disabled")
        self.assertEqual(device.uplink.lag, "LAG-1")

    def test_integration_ports_capture_roles(self):
        raw = {
            "mac": "AA:BB:CC:00:00:20",
            "name": "SW-API",
            "model": "USL24P",
            "type": "usw",
            "interfaces": [
                {
                    "idx": 1,
                    "status": "UP",
                    "speed": 1000,
                    "taggedVlans": [10, 20],
                    "stpState": "blocking",
                    "portProfile": "Trunk-All",
                    "opMode": "aggregate",
                    "aggregateMembers": [2],
                },
                {"idx": 2, "status": "UP", "speed": 1000},
            ],
            "uplink": {"port_idx": 1, "uplink_mac": "AA:BB:CC:00:00:01"},
        }
        device = collect.device_from_integration(raw)
        self.assertEqual(device.ports[0].tagged_vlans, [10, 20])
        self.assertEqual(device.ports[0].profile, "Trunk-All")
        self.assertEqual(device.ports[0].stp_state, "blocking")
        self.assertEqual(device.ports[0].lag, "LAG-1")
        self.assertEqual(device.ports[1].lag, "LAG-1")
        self.assertEqual(device.uplink.lag, "LAG-1")

    def test_portconf_names_are_parsed(self):
        names = collect.portconf_names_from_legacy(
            [{"_id": "pc-1", "name": "Trunk-All"}, {"_id": "pc-2"}]
        )
        self.assertEqual(names, {"pc-1": "Trunk-All"})

    def test_int_values_accepts_bracket_strings(self):
        self.assertEqual(collect._int_values("[10, 20, 0, 4095]"), [10, 20])
        self.assertEqual(collect._int_values("1 20,30"), [1, 20, 30])


class GraphSwitchingTests(unittest.TestCase):
    def test_stats_count_vlans_roles_and_lags(self):
        graph = build(clients="none")
        stats = graph.stats
        self.assertEqual(stats["vlan_count"], 4)
        self.assertEqual(stats["vlans"], [1, 10, 20, 30])
        self.assertEqual(stats["trunk_ports"], 4)
        self.assertEqual(stats["lag_ports"], 4)
        self.assertEqual(stats["blocked_ports"], 2)
        self.assertEqual(stats["disabled_ports"], 1)

    def test_uplink_edge_is_marked_as_lag(self):
        graph = build(clients="none")
        nodes = {node.label: node for node in graph.nodes}
        edge = next(
            edge
            for edge in graph.edges
            if edge.source == nodes["UDM-Pro"].id and edge.target == nodes["SW-Core"].id
        )
        self.assertEqual(edge.meta["lag"], "LAG-Core")
        self.assertFalse(edge.meta["blocked"])
        self.assertIn("LAG-Core", edge.label)

    def test_blocked_port_marks_the_edge(self):
        snapshot = demo_snapshot()
        child = next(device for device in snapshot.devices if device.name == "AP-Lobby")
        child.uplink.port_idx = 8
        child.uplink.remote_port = 8
        graph = build_graph(snapshot, Filters(clients="none"))
        nodes = {node.label: node for node in graph.nodes}
        edge = next(
            edge
            for edge in graph.edges
            if edge.source == nodes["SW-Core"].id and edge.target == nodes["AP-Lobby"].id
        )
        self.assertTrue(edge.meta["blocked"])

    def test_revision_tracks_switching_state(self):
        first = demo_snapshot()
        trunk = demo_snapshot()
        port = next(port for device in trunk.devices for port in device.ports if port.tagged_vlans)
        port.tagged_vlans.append(99)
        self.assertNotEqual(
            versions.snapshot_revision(first), versions.snapshot_revision(trunk)
        )

        lag = demo_snapshot()
        member = next(port for device in lag.devices for port in device.ports if port.lag)
        member.lag = "LAG-Other"
        self.assertNotEqual(
            versions.snapshot_revision(first), versions.snapshot_revision(lag)
        )

        stp = demo_snapshot()
        blocked = next(
            port for device in stp.devices for port in device.ports if port.stp_state
        )
        blocked.stp_state = "forwarding"
        self.assertNotEqual(
            versions.snapshot_revision(first), versions.snapshot_revision(stp)
        )

    def test_port_roles_are_exposed_on_nodes(self):
        graph = build(clients="none")
        node = next(item for item in graph.nodes if item.label == "SW-Core")
        ports = {port.idx: port for port in node.ports}
        self.assertTrue(ports[1].lag)
        self.assertEqual(ports[8].stp_state, "blocking")
        self.assertEqual(ports[25].tagged_vlans, [1, 10, 20, 30])
        self.assertTrue(ports[26].disabled)


class SwitchingRenderTests(unittest.TestCase):
    def test_drawio_draws_trunk_lag_blocked_and_disabled_markers(self):
        graph = build(clients="none")
        xml = emit_drawio(graph)
        root = ET.fromstring(xml)
        cells = {cell.get("id"): cell for cell in root.iter("mxCell") if cell.get("id")}
        core = f"n:dev:{SW_A.replace(':', '-')}"
        office = f"n:dev:{SW_B.replace(':', '-')}"

        self.assertIn(f"{core}:p25:trunk", cells)
        self.assertIn(f"{core}:p1:lag", cells)
        self.assertIn(f"{core}:p8:trunk", cells)
        self.assertIn(f"{core}:p26", cells)
        self.assertIn("legend:role:trunk", cells)
        self.assertIn("legend:role:lag:band", cells)
        self.assertIn("legend:link:lag", cells)

        self.assertIn("fillColor=#2563eb", cells[f"{core}:p25:trunk"].get("style"))
        self.assertIn("fillColor=#0f766e", cells[f"{core}:p1:lag"].get("style"))
        self.assertIn("strokeColor=#dc2626", cells[f"{core}:p8"].get("style"))
        self.assertIn("dashed=1", cells[f"{core}:p26"].get("style"))
        self.assertIn("legend:role:blocked", cells)
        self.assertIn(f"{office}:p8:trunk", cells)
        self.assertIn("profiles AP-PoE", xml)
        self.assertIn("LAGs: LAG-Core", xml)
        self.assertIn("trunk ports 8,25,26", xml)

    def test_drawio_lag_edge_is_thick_and_teal(self):
        graph = build(clients="none")
        root = ET.fromstring(emit_drawio(graph))
        nodes = {node.label: node for node in graph.nodes}
        edges = [cell for cell in root.iter("mxCell") if cell.get("edge") == "1"]
        edge = next(
            cell
            for cell in edges
            if cell.get("source") == nodes["UDM-Pro"].id
            and cell.get("target") == nodes["SW-Core"].id
        )
        style = edge.get("style")
        self.assertIn("strokeWidth=4", style)
        self.assertIn("strokeColor=#0f766e", style)
        self.assertIn("LAG-Core", edge.get("value"))

    def test_svg_has_role_overlays_and_legend_items(self):
        graph = build(clients="none")
        svg = emit_svg(graph)
        self.assertIn(">Trunk<", svg)
        self.assertIn(">Access VLAN<", svg)
        self.assertIn(">STP blocked<", svg)
        self.assertIn(">Disabled<", svg)
        self.assertIn(f'fill="{panels.TRUNK_COLOUR}"', svg)
        self.assertIn(f'fill="{panels.LAG_COLOUR}"', svg)
        self.assertIn(f'stroke="{panels.BLOCKED_COLOUR}"', svg)
        self.assertIn('stroke-width="4"', svg)

    def test_report_ports_column_includes_roles(self):
        device = Device(
            mac="aa:bb:cc:00:00:30",
            name="SW-Label",
            family="switch",
            ports=[
                Port(idx=1, up=True, tagged_vlans=[20], lag="LAG-1"),
                Port(idx=2, up=True, vlan=1, stp_state="blocking"),
                Port(idx=3, disabled=True),
            ],
        )
        label = _ports_label(device)
        self.assertIn("2/3 up", label)
        self.assertIn("1 trunk", label)
        self.assertIn("1 LAG", label)
        self.assertIn("1 blocked", label)
        self.assertIn("1 disabled", label)
        self.assertIn("VLANs 1,20", label)

    def test_topology_picker_exposes_port_roles(self):
        data = filter_options(demo_snapshot())
        core = next(item for item in data["devices"] if item["mac"] == SW_A)
        port = next(item for item in core["ports"] if item["idx"] == 8)
        self.assertEqual(port["tagged_vlans"], [10, 20])
        self.assertEqual(port["profile"], "Trunk-All")
        self.assertEqual(port["stp_state"], "blocking")
        lag_port = next(item for item in core["ports"] if item["idx"] == 1)
        self.assertEqual(lag_port["lag"], "LAG-Core")


if __name__ == "__main__":
    unittest.main()

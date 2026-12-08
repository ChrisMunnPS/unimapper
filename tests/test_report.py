import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import collect, report
from app.controllers.demo import demo_snapshot
from app.models import FirewallRule, Network, Snapshot, Wlan


class NetworkParsingTests(unittest.TestCase):
    def test_wan_network_dns_and_subnet(self):
        raw = [
            {
                "_id": "wan",
                "name": "WAN",
                "purpose": "wan",
                "wan_ip": "203.0.113.5",
                "wan_netmask": "255.255.255.0",
                "wan_gateway": "203.0.113.1",
                "wan_dns1": "1.1.1.1",
                "wan_dns2": "9.9.9.9",
            }
        ]
        network = collect.networks_from_legacy(raw)[0]
        self.assertEqual(network.subnet, "203.0.113.0/24")
        self.assertEqual(network.gateway, "203.0.113.1")
        self.assertEqual(network.dns, ["1.1.1.1", "9.9.9.9"])
        self.assertIsNone(network.vlan)
        self.assertFalse(network.dhcp_enabled)

    def test_lan_dhcp_details_and_gateway_fallback(self):
        raw = [
            {
                "_id": "lan",
                "name": "LAN",
                "purpose": "corporate",
                "ip_subnet": "10.0.0.1/24",
                "vlan": 10,
                "dhcpd_enabled": True,
                "dhcpd_start": "10.0.0.100",
                "dhcpd_stop": "10.0.0.200",
                "dhcpd_dns_enabled": True,
                "dhcpd_dns_1": "10.0.0.1",
                "domain_name": "corp.example",
            }
        ]
        network = collect.networks_from_legacy(raw)[0]
        self.assertEqual(network.vlan, 10)
        self.assertEqual(network.subnet, "10.0.0.0/24")
        self.assertEqual(network.gateway, "10.0.0.1")
        self.assertTrue(network.dhcp_enabled)
        self.assertEqual(network.dhcp_start, "10.0.0.100")
        self.assertEqual(network.dns, ["10.0.0.1"])
        self.assertEqual(network.domain, "corp.example")

    def test_missing_vlan_becomes_none(self):
        network = collect.networks_from_legacy([{"name": "Plain", "vlan": 0}])[0]
        self.assertIsNone(network.vlan)


class WlanParsingTests(unittest.TestCase):
    def setUp(self):
        self.networks = {
            "lan": collect.networks_from_legacy(
                [{"_id": "lan", "name": "LAN", "vlan": 10, "purpose": "corporate"}]
            )[0]
        }

    def test_security_band_and_filters(self):
        raw = [
            {
                "_id": "w1",
                "name": "Corp",
                "enabled": True,
                "security": "wpa2",
                "wpa_mode": "wpa2",
                "networkconf_id": "lan",
                "wlan_band": "both",
                "hide_ssid": True,
                "mac_filter_enabled": True,
                "mac_filter_policy": "allow",
            },
            {"_id": "w2", "name": "Open", "security": "open"},
            {"_id": "w3", "name": "Modern", "security": "wpa2", "wpa3_support": True},
            {"_id": "w4", "name": "Guests", "security": "open", "is_guest": True},
        ]
        wlans = collect.wlans_from_legacy(raw, self.networks)
        self.assertEqual([wlan.name for wlan in wlans], ["Corp", "Guests", "Modern", "Open"])
        corp = wlans[0]
        self.assertEqual(corp.security, "WPA2")
        self.assertEqual(corp.band, "2.4 + 5 GHz")
        self.assertEqual(corp.vlan, 10)
        self.assertTrue(corp.hidden)
        self.assertEqual(corp.mac_filter, "Allow list")
        self.assertEqual(wlans[1].security, "Open")
        self.assertTrue(wlans[1].guest)
        self.assertEqual(wlans[2].security, "WPA3")
        self.assertEqual(wlans[3].security, "Open")


class FirewallParsingTests(unittest.TestCase):
    def test_legacy_rule_with_group_and_port(self):
        groups = collect.firewall_groups_from_legacy([{"_id": "g1", "name": "RFC1918"}])
        rules = collect.firewall_rules_from_legacy(
            [
                {
                    "_id": "r1",
                    "name": "Block IoT",
                    "enabled": False,
                    "action": "drop",
                    "ruleset": "LAN_IN",
                    "protocol": "all",
                    "src_address": "10.0.20.0/24",
                    "dst_firewallgroup_ids": ["g1"],
                    "dst_port": "22",
                    "rule_index": 2000,
                }
            ],
            groups,
        )
        rule = rules[0]
        self.assertFalse(rule.enabled)
        self.assertEqual(rule.action, "Block")
        self.assertEqual(rule.ruleset, "LAN in")
        self.assertEqual(rule.protocol, "All")
        self.assertEqual(rule.source, "10.0.20.0/24")
        self.assertEqual(rule.destination, "RFC1918")
        self.assertEqual(rule.port, "dst 22")

    def test_zone_policy_labels(self):
        zones = collect.firewall_zones_from_legacy([{"_id": "z1", "name": "Internal"}])
        rules = collect.firewall_policies_from_legacy(
            [
                {
                    "name": "Allow web",
                    "action": "accept",
                    "protocol": "tcp_udp",
                    "source": {"zone_id": "z1", "ips": ["10.0.0.10"]},
                    "destination": {"zone_id": "z1"},
                    "precedence": 5,
                }
            ],
            zones,
        )
        rule = rules[0]
        self.assertEqual(rule.action, "Allow")
        self.assertEqual(rule.protocol, "TCP/UDP")
        self.assertEqual(rule.ruleset, "Zone policy")
        self.assertIn("Internal", rule.source)
        self.assertIn("10.0.0.10", rule.source)
        self.assertEqual(rule.destination, "Internal")
        self.assertEqual(rule.order, 5)


class IntegrationParsingTests(unittest.TestCase):
    def test_wlans_and_rules(self):
        nets = {"n1": Network(id="n1", name="LAN", vlan=10)}
        wlans = collect.wlans_from_integration(
            [
                {
                    "id": "w1",
                    "name": "Corp",
                    "enabled": True,
                    "security": ["WPA2"],
                    "networkId": "n1",
                    "band": ["2.4", "5"],
                },
                {"id": "w2", "name": "Open", "security": ["Open"]},
            ],
            nets,
        )
        self.assertEqual(wlans[0].security, "WPA2")
        self.assertEqual(wlans[0].band, "2.4 + 5 GHz")
        self.assertEqual(wlans[0].vlan, 10)
        self.assertEqual(wlans[1].security, "Open")

        rules = collect.firewall_rules_from_integration(
            [
                {
                    "id": "r1",
                    "name": "Allow DNS",
                    "action": "allow",
                    "protocol": "tcp_udp",
                    "source": {"zone_id": "z1"},
                    "destination": {"zone_id": "z2"},
                    "index": 2,
                }
            ]
        )
        self.assertEqual(rules[0].action, "Allow")
        self.assertEqual(rules[0].protocol, "TCP/UDP")
        self.assertEqual(rules[0].ruleset, "Rule")


class HealthParsingTests(unittest.TestCase):
    def test_health_details(self):
        health = collect.health_from_legacy(
            [
                {
                    "subsystem": "www",
                    "status": "ok",
                    "wan_ip": "203.0.113.5",
                    "isp_name": "Example Fiber",
                    "num_user": 3,
                    "num_guest": 1,
                    "latency": 4,
                    "uptime": 90061,
                }
            ]
        )[0]
        self.assertEqual(health.name, "Internet")
        self.assertEqual(health.wan_ip, "203.0.113.5")
        self.assertEqual(health.isp, "Example Fiber")
        self.assertEqual(health.users, 4)
        self.assertEqual(health.uptime, 90061)
        self.assertIn("203.0.113.5", health.detail)
        self.assertIn("4 ms", health.detail)


class ReportTests(unittest.TestCase):
    def test_demo_report_sections(self):
        data = report.build_report(demo_snapshot())
        ids = [section["id"] for section in data["sections"]]
        self.assertEqual(
            ids,
            ["health", "checks", "networks", "wlans", "firewall", "devices", "clients"],
        )
        checks = next(section for section in data["sections"] if section["id"] == "checks")
        self.assertEqual(checks["rows"], [["Firewall rule disabled", "Lab SSH", "LAN in · Allow"]])
        summary = {item["label"]: item for item in data["summary"]}
        self.assertEqual(summary["Networks"]["value"], "3")
        self.assertEqual(summary["SSIDs"]["value"], "3")
        self.assertEqual(summary["Firewall rules"]["value"], "6")
        self.assertEqual(summary["PoE draw"]["value"], "52.0 W")
        self.assertEqual(data["meta"]["app"], "UniMapper")

    def test_no_health_section_without_health(self):
        snapshot = Snapshot(site="default", site_name="Lab", health=[])
        data = report.build_report(snapshot)
        self.assertNotIn("health", [section["id"] for section in data["sections"]])

    def test_support_checks_flag_open_wifi(self):
        snapshot = Snapshot(
            site="default",
            site_name="Lab",
            wlans=[Wlan(id="w1", name="Free Wi-Fi", security="Open", vlan=30)],
        )
        data = report.build_report(snapshot)
        checks = next(section for section in data["sections"] if section["id"] == "checks")
        self.assertEqual(checks["rows"][0][0], "Open Wi-Fi")
        self.assertEqual(checks["rows"][0][1], "Free Wi-Fi")
        self.assertIn("VLAN 30", checks["rows"][0][2])

    def test_markdown_tables_escape_pipes(self):
        snapshot = Snapshot(
            site="default",
            site_name="Site",
            firewall_rules=[
                FirewallRule(
                    name="Pipes | inside",
                    action="Allow",
                    ruleset="LAN in",
                    source="Any",
                    destination="Any",
                )
            ],
        )
        text = report.to_markdown(report.build_report(snapshot))
        self.assertIn("Pipes \\| inside", text)
        self.assertIn("## Firewall rules", text)

    def test_html_escapes_controller_content(self):
        snapshot = Snapshot(
            site="default",
            site_name="Site",
            firewall_rules=[
                FirewallRule(
                    name="<script>alert(1)</script>",
                    action="Allow",
                    ruleset="LAN in",
                    source="Any",
                    destination="Any",
                )
            ],
        )
        page = report.to_html(report.build_report(snapshot))
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_filename_is_safe(self):
        snapshot = Snapshot(site="default", site_name="Head Office / Floor 2")
        self.assertEqual(report.filename(snapshot, "html"), "Head-Office---Floor-2-report.html")


if __name__ == "__main__":
    unittest.main()

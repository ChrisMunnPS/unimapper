import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import collect, report
from app.controllers.demo import demo_snapshot
from app.models import Device, FirewallRule, Network, Port, Snapshot, Wlan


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
                    "xput_down": 940.0,
                    "xput_up": 120.5,
                }
            ]
        )[0]
        self.assertEqual(health.name, "Internet")
        self.assertEqual(health.wan_ip, "203.0.113.5")
        self.assertEqual(health.isp, "Example Fiber")
        self.assertEqual(health.users, 4)
        self.assertEqual(health.uptime, 90061)
        self.assertEqual(health.latency, 4)
        self.assertEqual(health.down, 940.0)
        self.assertEqual(health.up, 120.5)
        self.assertIn("203.0.113.5", health.detail)
        self.assertIn("4 ms", health.detail)
        self.assertIn("↓ 940 / ↑ 120 Mbps", health.detail)


class DeviceHealthParsingTests(unittest.TestCase):
    def test_legacy_health_metrics_and_errors(self):
        raw = {
            "mac": "AA:BB:CC:00:00:10",
            "name": "SW-Health",
            "model": "USL24P",
            "type": "usw",
            "ip": "10.0.0.2",
            "version": "7.1.2",
            "uptime": 90061,
            "system-stats": {"cpu": "12.5", "mem": "48.0"},
            "temperatures": [
                {"name": "Board", "value": 55.0},
                {"name": "CPU", "value": 61},
            ],
            "total_max_power": 95,
            "total_used_power": 42.5,
            "upgradable": True,
            "upgrade_to_firmware": "7.1.5",
            "port_table": [
                {
                    "port_idx": 1,
                    "up": True,
                    "rx_errors": 3,
                    "tx_errors": 2,
                    "rx_dropped": 1,
                    "tx_dropped": 4,
                }
            ],
        }
        device = collect.device_from_legacy(raw, {})
        self.assertEqual(device.cpu, 12.5)
        self.assertEqual(device.memory, 48.0)
        self.assertEqual(device.temperature, 61.0)
        self.assertEqual(device.poe_budget, 95.0)
        self.assertEqual(device.poe_used, 42.5)
        self.assertEqual(device.firmware_latest, "7.1.5")
        self.assertTrue(device.firmware_update)
        port = device.ports[0]
        self.assertEqual(port.errors, 5)
        self.assertEqual(port.drops, 5)

    def test_poe_falls_back_to_port_draw(self):
        raw = {
            "mac": "AA:BB:CC:00:00:11",
            "name": "SW-PoE",
            "model": "USL8P",
            "type": "usw",
            "total_max_power": 60,
            "port_table": [
                {"port_idx": 1, "up": True, "port_poe": True, "poe_enable": True, "poe_power": "6.5"},
                {"port_idx": 2, "up": True, "port_poe": True, "poe_enable": True, "poe_power": "6.5"},
            ],
        }
        device = collect.device_from_legacy(raw, {})
        self.assertEqual(device.poe_budget, 60.0)
        self.assertEqual(device.poe_used, 13.0)

    def test_integration_health_metrics(self):
        raw = {
            "macAddress": "AA:BB:CC:00:00:12",
            "model": "USW24",
            "type": "usw",
            "state": "ONLINE",
            "firmwareVersion": "7.1.2",
            "latestFirmwareVersion": "7.1.5",
            "cpuUtilizationPct": 10,
            "memoryUtilizationPct": 35,
            "temperature": 49,
            "uptimeSec": 3600,
            "upgradable": True,
        }
        device = collect.device_from_integration(raw)
        self.assertEqual(device.cpu, 10.0)
        self.assertEqual(device.memory, 35.0)
        self.assertEqual(device.temperature, 49.0)
        self.assertEqual(device.uptime, 3600)
        self.assertEqual(device.firmware_latest, "7.1.5")
        self.assertTrue(device.firmware_update)

    def test_general_temperature_and_latest_firmware_fallback(self):
        raw = {
            "mac": "AA:BB:CC:00:00:13",
            "name": "AP",
            "model": "U6PRO",
            "type": "uap",
            "version": "6.6.55",
            "upgradeable": True,
            "upgrade_to_firmware": "6.6.60",
            "general_temperature": 44,
        }
        device = collect.device_from_legacy(raw, {})
        self.assertEqual(device.temperature, 44.0)
        self.assertTrue(device.firmware_update)


class ReportTests(unittest.TestCase):
    def test_demo_report_sections(self):
        data = report.build_report(demo_snapshot())
        ids = [section["id"] for section in data["sections"]]
        self.assertEqual(
            ids,
            ["health", "checks", "networks", "wlans", "firewall", "devices", "clients"],
        )
        checks = next(section for section in data["sections"] if section["id"] == "checks")
        self.assertEqual(
            checks["rows"],
            [
                ["Firmware update", "UDM-Pro", "4.0.6 → 4.0.8"],
                ["Firmware update", "SW-Core", "7.1.2 → 7.1.5"],
                ["Firewall rule disabled", "Lab SSH", "LAN in · Allow"],
            ],
        )
        summary = {item["label"]: item for item in data["summary"]}
        self.assertEqual(summary["Firmware updates"]["value"], "2")
        self.assertEqual(summary["Firmware updates"]["hint"], "updates available")
        summary = {item["label"]: item for item in data["summary"]}
        self.assertEqual(summary["Networks"]["value"], "3")
        self.assertEqual(summary["SSIDs"]["value"], "3")
        self.assertEqual(summary["Firewall rules"]["value"], "6")
        self.assertEqual(summary["PoE draw"]["value"], "52.0 W")
        self.assertEqual(data["meta"]["app"], "UniMapper")

    def test_device_health_columns_and_checks(self):
        device = Device(
            mac="AA:BB:CC:00:00:20",
            name="SW-Core",
            model="USL24P",
            model_name="Switch 24 PoE",
            family="switch",
            ip="10.0.0.2",
            version="7.1.2",
            cpu=12.4,
            memory=50.2,
            temperature=78.0,
            poe_budget=100.0,
            poe_used=95.0,
            firmware_latest="7.1.5",
            firmware_update=True,
            ports=[Port(idx=1, up=True, rx_errors=2, tx_dropped=3)],
            uptime=3600,
        )
        data = report.build_report(
            Snapshot(site="default", site_name="Lab", devices=[device], health=[])
        )
        section = next(item for item in data["sections"] if item["id"] == "devices")
        row = section["rows"][0]
        headers = section["headers"]
        self.assertEqual(row[headers.index("Firmware")], "7.1.2 → 7.1.5")
        self.assertEqual(row[headers.index("Load")], "12% CPU · 50% RAM")
        self.assertEqual(row[headers.index("Temp")], "78 °C")
        self.assertEqual(row[headers.index("PoE")], "95.0 / 100 W (95%)")
        self.assertEqual(row[headers.index("Errors")], "2 err · 3 drop")
        checks = next(
            item for item in data["sections"] if item["id"] == "checks"
        )["rows"]
        self.assertEqual(
            [check[0] for check in checks],
            ["Firmware update", "High temperature", "PoE budget nearly full"],
        )
        self.assertEqual(checks[0][2], "7.1.2 → 7.1.5")
        self.assertEqual(checks[1][2], "78 °C")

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

    def test_report_has_cover_assessment_and_recommendations(self):
        data = report.build_report(demo_snapshot())
        self.assertEqual(data["cover"]["title"], "Site handover report")
        self.assertEqual(data["cover"]["site"], "Default (Demo)")
        self.assertIn("Whole site", data["cover"]["scope"])
        self.assertIn("Confidential", data["cover"]["confidential"])
        self.assertEqual(data["score"]["value"], 94)
        self.assertEqual(data["score"]["grade"], "Excellent")
        self.assertEqual(data["score"]["counts"], {"high": 0, "medium": 0, "low": 3})
        self.assertTrue(data["executive_summary"])
        self.assertIn("Default (Demo) has 9 adopted devices", data["executive_summary"][0])
        priorities = [item["priority"] for item in data["recommendations"]]
        self.assertEqual(priorities, ["Low", "Low"])
        self.assertEqual(data["recommendations"][0]["title"], "Apply firmware updates")
        self.assertEqual(data["recommendations"][0]["count"], 2)
        self.assertIn("UDM-Pro", data["recommendations"][0]["detail"])

    def test_high_severity_findings_lower_the_score(self):
        device = Device(
            mac="AA:BB:CC:00:00:30",
            name="SW-Offline",
            model="USL24P",
            family="switch",
            state=0,
            firmware_update=True,
        )
        snapshot = Snapshot(
            site="default",
            site_name="Lab",
            devices=[device],
            wlans=[Wlan(id="w1", name="Open", security="Open", vlan=30)],
            health=[],
        )
        data = report.build_report(snapshot)
        self.assertEqual(data["score"]["counts"], {"high": 2, "medium": 0, "low": 1})
        self.assertEqual(data["score"]["value"], 68)
        self.assertEqual(data["score"]["grade"], "Fair")
        self.assertEqual(data["recommendations"][0]["priority"], "High")
        self.assertEqual(data["recommendations"][0]["count"], 1)

    def test_report_charts_and_contents(self):
        data = report.build_report(demo_snapshot())
        chart_ids = [chart["id"] for chart in data["charts"]]
        self.assertEqual(chart_ids, ["fleet", "clients", "firmware", "poe"])
        fleet = data["charts"][0]
        self.assertEqual(fleet["type"], "donut")
        self.assertEqual(fleet["center_value"], "100%")
        poe = data["charts"][-1]
        self.assertEqual(poe["type"], "bars")
        self.assertTrue(all(row["percent"] <= 100 for row in poe["rows"]))
        toc_ids = [entry["id"] for entry in data["toc"]]
        self.assertEqual(toc_ids[:4], ["executive", "metrics", "charts", "recommendations"])
        self.assertIn("devices", toc_ids)

    def test_empty_snapshot_scores_clean(self):
        data = report.build_report(Snapshot(site="default", site_name="Empty", health=[]))
        self.assertEqual(data["score"]["value"], 100)
        self.assertEqual(data["score"]["grade"], "Excellent")
        self.assertEqual(data["recommendations"][0]["priority"], "Clear")
        self.assertEqual(data["charts"], [])
        self.assertEqual(data["toc"][-1]["count"], 0)

    def test_markdown_and_html_include_report_2_sections(self):
        data = report.build_report(demo_snapshot())
        markdown = report.to_markdown(data)
        self.assertIn("## Assessment — 94/100 (Excellent)", markdown)
        self.assertIn("## Recommendations", markdown)
        self.assertIn("### Low · Apply firmware updates", markdown)
        self.assertIn("### Low · Review disabled firewall rules", markdown)
        page = report.to_html(data)
        self.assertIn('class="cover"', page)
        self.assertIn("Site handover report", page)
        self.assertIn("Executive summary", page)
        self.assertIn("report-donut", page)
        self.assertIn("Recommendations", page)
        self.assertIn("Confidential", page)
        self.assertIn('id="section-devices"', page)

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

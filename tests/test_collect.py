import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import collect, catalog
from app.models import Network

RAW_DEVICE = {
    "mac": "AA:BB:CC:00:00:10",
    "name": "SW-Test",
    "model": "USL24P",
    "type": "usw",
    "ip": "10.0.0.2",
    "version": "7.1.2",
    "adopted": True,
    "state": 1,
    "port_table": [
        {
            "port_idx": 1,
            "name": "Port 1",
            "up": True,
            "speed": 1000,
            "media": "GE",
            "port_poe": True,
            "poe_enable": True,
            "poe_power": "6.5",
            "native_networkconf_id": "net-iot",
        }
    ],
    "uplink": {
        "uplink_mac": "AA:BB:CC:00:00:01",
        "uplink_remote_port": 9,
        "port_idx": 2,
        "type": "wired",
        "speed": 1000,
        "rssi": 42,
    },
    "lldp_table": [
        {
            "chassis_id": "AA:BB:CC:DD:EE:FF",
            "system_name": "Neighbour",
            "port_id": "gi1",
            "local_port_idx": 1,
        }
    ],
}


class CollectTests(unittest.TestCase):
    def test_legacy_device_mapping(self):
        iot = Network(id="net-iot", name="IoT", vlan=20)
        device = collect.device_from_legacy(RAW_DEVICE, {"net-iot": iot})
        self.assertEqual(device.family, "switch")
        self.assertEqual(device.model_name, "USW-Pro-24-PoE")
        self.assertEqual(device.mac, "aa:bb:cc:00:00:10")
        self.assertEqual(device.ports[0].vlan, 20)
        self.assertTrue(device.ports[0].poe)
        self.assertAlmostEqual(device.ports[0].poe_power, 6.5)
        self.assertEqual(device.uplink.parent_mac, "aa:bb:cc:00:00:01")
        self.assertEqual(device.uplink.port_idx, 2)
        self.assertEqual(device.uplink.remote_port, 9)
        self.assertEqual(device.uplink.rssi, -42)
        self.assertEqual(device.lldp[0].mac, "aa:bb:cc:dd:ee:ff")
        self.assertEqual(device.lldp[0].local_port, 1)

    def test_legacy_client_mapping(self):
        iot = Network(id="net-iot", name="IoT", vlan=20)
        client = collect.client_from_legacy(
            {"mac": "11:22:33:44:55:66", "hostname": "cam", "ip": "10.0.20.5", "is_wired": True, "sw_mac": "AA:BB:CC:00:00:10", "sw_port": 4, "network_id": "net-iot"},
            {"net-iot": iot},
        )
        self.assertTrue(client.wired)
        self.assertEqual(client.switch_port, 4)
        self.assertEqual(client.vlan, 20)

    def test_alias_is_kept_separate_from_dhcp_hostname(self):
        # The legacy client list uses `name` for the operator's alias and
        # `hostname` for the DHCP-supplied name. They are not interchangeable.
        legacy = collect.client_from_legacy(
            {"mac": "38:a6:ce:a6:e8:34", "name": "Sky Q Top Box", "hostname": "wazuh"},
            {},
        )
        self.assertEqual(legacy.alias, "Sky Q Top Box")
        self.assertEqual(legacy.hostname, "wazuh")
        self.assertEqual(legacy.display_name, "Sky Q Top Box")

        no_alias = collect.client_from_legacy(
            {"mac": "38:a6:ce:a6:e8:35", "hostname": "configarr"}, {}
        )
        self.assertEqual(no_alias.alias, "")
        self.assertEqual(no_alias.display_name, "configarr")

        integration = collect.client_from_integration(
            {"mac": "38:a6:ce:a6:e8:36", "name": "Top Box", "hostname": "wazuh"}
        )
        self.assertEqual(integration.alias, "Top Box")
        self.assertEqual(integration.hostname, "wazuh")
        self.assertEqual(integration.display_name, "Top Box")

    def test_display_name_falls_back_to_mac(self):
        client = collect.client_from_legacy({"mac": "AA:BB:CC:DD:EE:FF"}, {})
        self.assertEqual(client.display_name, "aa:bb:cc:dd:ee:ff")

    def test_gateway_prefers_lan_management_address(self):
        # UDM consoles report the WAN address in `ip` and the management
        # address in `lan_ip`; the diagram should show the LAN address.
        gateway = collect.device_from_legacy(
            {
                "mac": "AA:BB:CC:00:00:01",
                "model": "UDMPRO",
                "type": "udm",
                "ip": "100.66.154.188",
                "lan_ip": "192.168.1.1",
            },
            {},
        )
        self.assertEqual(gateway.ip, "192.168.1.1")

    def test_switch_without_lan_ip_keeps_its_address(self):
        device = collect.device_from_legacy(
            {"mac": "AA:BB:CC:00:00:10", "model": "USL24P", "type": "usw", "ip": "10.0.0.2"},
            {},
        )
        self.assertEqual(device.ip, "10.0.0.2")

    def test_integration_gateway_prefers_lan_address(self):
        gateway = collect.device_from_integration(
            {
                "mac": "AA:BB:CC:00:00:01",
                "model": "UDMPRO",
                "type": "UDM",
                "ipAddress": "100.66.154.188",
                "lanIp": "192.168.1.1",
            }
        )
        self.assertEqual(gateway.ip, "192.168.1.1")

    def test_signal_is_normalised_to_negative_dbm(self):
        # Some firmware reports the magnitude; legacy and integration adapters
        # must agree so the diagram does not mix "51 dBm" and "-53 dBm".
        positive = collect.client_from_legacy(
            {"mac": "11:22:33:44:55:66", "signal": 51}, {}
        )
        negative = collect.client_from_legacy(
            {"mac": "11:22:33:44:55:67", "signal": -53}, {}
        )
        missing = collect.client_from_legacy({"mac": "11:22:33:44:55:68"}, {})
        integrated = collect.client_from_integration(
            {"mac": "11:22:33:44:55:69", "signal": 47}
        )

        self.assertEqual(positive.signal, -51)
        self.assertEqual(negative.signal, -53)
        self.assertIsNone(missing.signal)
        self.assertEqual(integrated.signal, -47)


class CatalogTests(unittest.TestCase):
    def test_legacy_model_codes_map_to_product_names(self):
        # U7PG2 is the UAP-AC-Pro, not a Wi-Fi 7 model; UAP6MP is the U6 Pro.
        self.assertEqual(catalog.lookup("U7PG2")["name"], "UAP-AC-Pro")
        self.assertEqual(catalog.lookup("UAP6MP")["name"], "U6 Pro")
        self.assertEqual(catalog.lookup("US16P150")["name"], "US-16-150W")
        self.assertEqual(catalog.family_for("US16P150"), "switch")

    def test_unknown_model_keeps_its_code(self):
        entry = catalog.lookup("UAP6MP-UNKNOWN", "uap")
        self.assertEqual(entry["name"], "UAP6MP-UNKNOWN")
        self.assertEqual(entry["family"], "ap")


if __name__ == "__main__":
    unittest.main()

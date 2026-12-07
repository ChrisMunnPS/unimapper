import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import collect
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


if __name__ == "__main__":
    unittest.main()

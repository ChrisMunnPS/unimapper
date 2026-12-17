import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import keepalive
from app.config import Settings
from app.controllers.registry import ControllerConfig
from app.models import Client, Snapshot


def snapshot_with(clients):
    return Snapshot(site="default", site_name="Home", clients=list(clients))


class FakeController:
    def __init__(self, snapshot, error=None):
        self._snapshot = snapshot
        self.error = error
        self.calls = []

    async def snapshot(self, site=None):
        self.calls.append(site)
        if self.error:
            raise self.error
        return self._snapshot


class FakeRegistry:
    def __init__(self, controllers):
        self.controllers = {
            controller_id: ControllerConfig(id=controller_id, name=controller_id, auth_mode="demo")
            for controller_id in controllers
        }
        self._controllers = controllers

    def client(self, controller_id):
        return self._controllers[controller_id]


class KeepaliveSelectionTests(unittest.TestCase):
    def test_pingable_address_rejects_unsafe_targets(self):
        self.assertEqual(keepalive.pingable_address("192.168.1.24"), "192.168.1.24")
        for value in (
            "",
            "not-an-ip",
            "192.168.1.999",
            "::1",
            "fe80::1",
            "127.0.0.1",
            "169.254.1.1",
            "224.0.0.1",
            "0.0.0.0",
            "255.255.255.255",
        ):
            self.assertIsNone(keepalive.pingable_address(value), value)

    def test_select_targets_only_offline_wired_ipv4_clients(self):
        clients = [
            Client(mac="aa:00:00:00:00:01", hostname="lxc-up", ip="192.168.1.24", wired=True, online=False),
            Client(mac="aa:00:00:00:00:02", hostname="lxc-online", ip="192.168.1.25", wired=True, online=True),
            Client(mac="aa:00:00:00:00:03", hostname="wifi", ip="192.168.1.26", wired=False, online=False),
            Client(mac="aa:00:00:00:00:04", hostname="v6", ip="2001:db8::1", wired=True, online=False),
            Client(mac="aa:00:00:00:00:05", hostname="no-ip", ip="", wired=True, online=False),
            # Two records for the same address are pinged once.
            Client(mac="aa:00:00:00:00:06", hostname="dup", ip="192.168.1.24", wired=True, online=False),
        ]
        targets = keepalive.select_targets(clients)
        self.assertEqual([client.ip for client in targets], ["192.168.1.24"])

    def test_settings_are_off_by_default(self):
        settings = Settings()
        self.assertFalse(settings.client_ping_enabled)
        self.assertGreater(settings.client_ping_interval, 0)
        self.assertGreater(settings.client_ping_timeout, 0)
        self.assertGreater(settings.client_ping_limit, 0)

    def test_ping_command_is_platform_specific(self):
        command = keepalive.ping_command("192.168.1.24", 2)
        self.assertEqual(command[-1], "192.168.1.24")
        if sys.platform.startswith("win"):
            self.assertIn("-n", command)
        else:
            self.assertEqual(command[1:3], ["-c", "1"])


class KeepaliveWorkerTests(unittest.TestCase):
    def test_run_once_pings_targets_and_records_stats(self):
        home = snapshot_with(
            [
                Client(mac="aa:00:00:00:00:01", hostname="configarr", ip="192.168.1.24", wired=True, online=False),
                Client(mac="aa:00:00:00:00:02", hostname="online", ip="192.168.1.25", wired=True, online=True),
            ]
        )
        office = snapshot_with(
            [Client(mac="aa:00:00:00:00:03", hostname="pve", ip="10.0.0.5", wired=True, online=False)]
        )
        registry = FakeRegistry({"home": FakeController(home), "office": FakeController(office)})
        settings = Settings(client_ping_enabled=True, client_ping_limit=10)
        pinged = []

        async def fake_ping(address, timeout):
            pinged.append((address, timeout))
            return address == "192.168.1.24"

        worker = keepalive.KeepaliveWorker(settings, registry, ping_func=fake_ping)
        replies = asyncio.run(worker.run_once())

        self.assertEqual(replies, 1)
        self.assertEqual(
            sorted(address for address, _timeout in pinged),
            ["10.0.0.5", "192.168.1.24"],
        )
        self.assertTrue(all(timeout == 2.0 for _address, timeout in pinged))
        status = worker.status()
        self.assertEqual(status["runs"], 1)
        self.assertEqual(status["targets"], 2)
        self.assertEqual(status["replies"], 1)
        self.assertGreater(status["last_run"], 0)

    def test_controller_error_does_not_stop_other_controllers(self):
        broken = FakeController(None, error=RuntimeError("controller offline"))
        good = snapshot_with(
            [Client(mac="aa:00:00:00:00:01", ip="192.168.1.24", wired=True, online=False)]
        )
        registry = FakeRegistry({"broken": broken, "good": FakeController(good)})
        worker = keepalive.KeepaliveWorker(
            Settings(client_ping_enabled=True),
            registry,
            ping_func=lambda address, timeout: asyncio.sleep(0, result=True),
        )
        replies = asyncio.run(worker.run_once())
        self.assertEqual(replies, 1)
        self.assertIn("broken", worker.status()["last_error"])

    def test_limit_caps_targets_per_cycle(self):
        clients = [
            Client(mac=f"aa:00:00:00:01:{index:02x}", ip=f"192.168.1.{index + 1}", wired=True, online=False)
            for index in range(5)
        ]
        registry = FakeRegistry({"home": FakeController(snapshot_with(clients))})
        pinged = []

        async def fake_ping(address, timeout):
            pinged.append(address)
            return True

        worker = keepalive.KeepaliveWorker(
            Settings(client_ping_enabled=True, client_ping_limit=2),
            registry,
            ping_func=fake_ping,
        )
        replies = asyncio.run(worker.run_once())
        self.assertEqual(replies, 2)
        self.assertEqual(len(pinged), 2)

    def test_worker_task_starts_and_stops_cleanly(self):
        registry = FakeRegistry({"home": FakeController(snapshot_with([]))})

        async def scenario():
            settings = Settings(client_ping_enabled=True, client_ping_interval=3600)
            worker = keepalive.KeepaliveWorker(
                settings,
                registry,
                ping_func=lambda address, timeout: asyncio.sleep(0, result=False),
            )
            worker.start()
            self.assertIsNotNone(worker._task)
            await asyncio.sleep(0)
            await worker.stop()
            self.assertIsNone(worker._task)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()

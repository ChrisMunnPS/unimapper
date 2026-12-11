import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import health
from app.models import HealthItem, Snapshot


def _snapshot(items):
    return Snapshot(site="default", site_name="Default", health=items)


class WanSummaryTests(unittest.TestCase):
    def test_merges_www_and_wan_items(self):
        summary = health.wan_summary(
            _snapshot(
                [
                    HealthItem(
                        name="Internet",
                        status="ok",
                        wan_ip="203.0.113.5",
                        isp="Example Fiber",
                        detail="203.0.113.5 · Example Fiber",
                    ),
                    HealthItem(
                        name="WAN",
                        status="ok",
                        detail="4 ms",
                        uptime=90061,
                        latency=4,
                        down=940,
                        up=120,
                    ),
                ]
            )
        )

        self.assertEqual(summary["ip"], "203.0.113.5")
        self.assertEqual(summary["isp"], "Example Fiber")
        self.assertEqual(summary["latency"], 4)
        self.assertEqual(summary["down"], 940)
        self.assertEqual(summary["up"], 120)
        self.assertEqual(summary["uptime"], 90061)
        self.assertEqual(summary["tone"], "ok")

    def test_status_comes_from_the_wan_item(self):
        summary = health.wan_summary(
            _snapshot(
                [
                    HealthItem(name="WAN", status="warn"),
                    HealthItem(name="Internet", status="ok", wan_ip="203.0.113.5"),
                ]
            )
        )

        self.assertEqual(summary["name"], "WAN")
        self.assertEqual(summary["status"], "warn")
        self.assertEqual(summary["tone"], "warn")

    def test_www_item_alone_still_summarises(self):
        summary = health.wan_summary(
            _snapshot([HealthItem(name="Internet", status="ok", wan_ip="203.0.113.5")])
        )

        self.assertEqual(summary["name"], "Internet")
        self.assertEqual(summary["ip"], "203.0.113.5")
        self.assertEqual(summary["isp"], "")
        self.assertIsNone(summary["latency"])

    def test_empty_health_returns_nothing(self):
        self.assertEqual(health.wan_summary(_snapshot([])), {})

    def test_tone_classes(self):
        self.assertEqual(health.tone("ok"), "ok")
        self.assertEqual(health.tone("UP"), "ok")
        self.assertEqual(health.tone("degraded"), "warn")
        self.assertEqual(health.tone("down"), "error")
        self.assertEqual(health.tone(""), "muted")


if __name__ == "__main__":
    unittest.main()

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import health
from app.controllers.demo import demo_snapshot
from app.drawio import emit_drawio
from app.graph import INTERNET_ID, Filters, build_graph
from app.models import HealthItem, Snapshot
from app.preview import emit_svg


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


class InternetNodeTests(unittest.TestCase):
    def test_internet_node_carries_wan_health(self):
        graph = build_graph(demo_snapshot(), Filters())
        node = next(n for n in graph.nodes if n.id == INTERNET_ID)

        self.assertEqual(node.sublabel, "203.0.113.42 · 4 ms")
        self.assertEqual(node.meta["wan_tone"], "ok")
        self.assertEqual(node.meta["wan_isp"], "Example Fiber")

    def test_internet_node_is_plain_without_health(self):
        snapshot = demo_snapshot()
        snapshot.health = []
        graph = build_graph(snapshot, Filters())
        node = next(n for n in graph.nodes if n.id == INTERNET_ID)

        self.assertEqual(node.sublabel, "")
        self.assertEqual(node.meta["wan_tone"], "")

    def test_drawio_and_preview_show_wan_details(self):
        graph = build_graph(demo_snapshot(), Filters())
        xml = emit_drawio(graph)
        svg = emit_svg(graph)

        self.assertIn("203.0.113.42", xml)
        self.assertIn("#16a34a", xml)
        self.assertIn("203.0.113.42", svg)


if __name__ == "__main__":
    unittest.main()

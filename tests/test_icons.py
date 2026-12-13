import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from app import drawio, icons, preview
from app.models import Graph, Node

SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 40">'
    '<rect width="100" height="40" fill="#111827"/></svg>'
)


def _node(kind: str, model: str = "", **kwargs) -> Node:
    return Node(
        id=f"n:{kind}",
        kind=kind,
        label=kind.title(),
        width=kwargs.pop("width", 180.0),
        height=kwargs.pop("height", 46.0),
        meta={"model": model, "model_name": "", "family": kind},
        **kwargs,
    )


class IconPackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "UDMPRO.svg").write_text(SVG, encoding="utf-8")
        (self.dir / "switch.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        (self.dir / "ap.svg").write_text(SVG, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolves_model_code_case_insensitively(self):
        pack = icons.IconPack(self.dir)
        node = _node("gateway", model="UDM-Pro")
        icon = pack.resolve(node)
        self.assertIsNotNone(icon)
        self.assertEqual(icon.name, "UDMPRO.svg")
        self.assertEqual(icon.mime, "image/svg+xml")

    def test_falls_back_to_family(self):
        pack = icons.IconPack(self.dir)
        self.assertEqual(pack.resolve(_node("switch", model="USW-UNKNOWN")).name, "switch.png")
        self.assertEqual(pack.resolve(_node("ap", model="U6-Unknown")).name, "ap.svg")
        self.assertIsNone(pack.resolve(_node("nvr", model="UNVR")))

    def test_resolves_device_name_when_model_is_unknown(self):
        (self.dir / "US 16 PoE 150W.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        pack = icons.IconPack(self.dir)
        node = Node(
            id="n:switch",
            kind="switch",
            label="US 16 PoE 150W",
            width=180.0,
            height=46.0,
            meta={"model": "US16P150", "model_name": "US16P150", "family": "switch"},
        )
        self.assertEqual(pack.resolve(node).name, "US 16 PoE 150W.png")

    def test_prefers_svg_over_raster_for_same_stem(self):
        (self.dir / "pdu.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        (self.dir / "pdu.svg").write_text(SVG, encoding="utf-8")
        pack = icons.IconPack(self.dir)
        self.assertEqual(pack.resolve(_node("pdu")).name, "pdu.svg")

    def test_missing_directory_is_empty(self):
        pack = icons.IconPack(self.dir / "does-not-exist")
        self.assertEqual(pack.count(), 0)
        self.assertIsNone(pack.resolve(_node("switch")))

    def test_oversized_file_is_ignored(self):
        pack = icons.IconPack(self.dir, max_bytes=10)
        self.assertIsNone(pack.resolve(_node("gateway", model="UDMPRO")))

    def test_data_uris_use_correct_drawio_form(self):
        pack = icons.IconPack(self.dir)
        icon = pack.resolve(_node("gateway", model="UDMPRO"))
        self.assertTrue(icon.href.startswith("data:image/svg+xml;base64,"))
        self.assertTrue(icon.drawio_uri.startswith("data:image/svg+xml,"))
        self.assertNotIn(";base64", icon.drawio_uri)


class DecorateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "gateway.svg").write_text(SVG, encoding="utf-8")
        (self.dir / "switch.svg").write_text(SVG, encoding="utf-8")
        (self.dir / "ap.svg").write_text(SVG, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_decorate_grows_device_cards_and_keeps_clients_compact(self):
        gateway = _node("gateway", height=58.0)
        switch = _node("switch", height=46.0)
        client = _node("client", width=124.0, height=32.0)
        graph = Graph(title="Lab", nodes=[gateway, switch, client])

        icons.decorate(graph, icons.IconPack(self.dir))

        self.assertGreaterEqual(gateway.height, 100.0)
        self.assertGreaterEqual(switch.height, 92.0)
        self.assertEqual(client.height, 32.0)
        self.assertTrue(icons.has_icon(gateway))
        self.assertTrue(icons.has_icon(switch))
        self.assertFalse(icons.has_icon(client))

    def test_drawio_embeds_icon_image_cells(self):
        gateway = _node("gateway", height=58.0)
        graph = Graph(title="Lab", nodes=[gateway])
        icons.decorate(graph, icons.IconPack(self.dir))

        xml = drawio.emit_drawio(graph)
        self.assertIn("shape=image;", xml)
        self.assertIn("image=data:image/svg+xml,", xml)
        self.assertNotIn(";base64", xml)

        root = ET.fromstring(xml.split("\n", 1)[1])
        cells = root.findall(".//mxCell")
        icon_cell = next(cell for cell in cells if cell.get("id") == "n:gateway:icon")
        self.assertEqual(icon_cell.get("parent"), "n:gateway")
        geometry = icon_cell.find("mxGeometry")
        self.assertLess(float(geometry.get("y")), gateway.height)
        self.assertGreater(float(geometry.get("width")), 0)

    def test_preview_embeds_icon_images(self):
        gateway = _node("gateway", height=58.0)
        graph = Graph(title="Lab", nodes=[gateway])
        icons.decorate(graph, icons.IconPack(self.dir))

        svg = preview.emit_svg(graph)
        self.assertIn("<image ", svg)
        self.assertIn("xlink:href=\"data:image/svg+xml;base64,", svg)
        self.assertIn('preserveAspectRatio="xMidYMid meet"', svg)

    def test_no_pack_keeps_native_shapes(self):
        gateway = _node("gateway", height=58.0)
        graph = Graph(title="Lab", nodes=[gateway])

        icons.decorate(graph, None)
        xml = drawio.emit_drawio(graph)

        self.assertEqual(gateway.height, 58.0)
        self.assertNotIn("shape=image;", xml)
        self.assertNotIn("<image ", preview.emit_svg(graph))

    def test_ap_icon_replaces_led(self):
        ap = _node("ap", width=64.0, height=64.0)
        graph = Graph(title="Lab", nodes=[ap])
        icons.decorate(graph, icons.IconPack(self.dir))

        xml = drawio.emit_drawio(graph)
        self.assertNotIn('id="n:ap:led"', xml)
        self.assertIn('fillColor=#ffffff', xml)


if __name__ == "__main__":
    unittest.main()

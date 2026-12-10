"""Legend shared by the draw.io export and the SVG preview.

Keeping the wording and swatch colours here means both renderers tell the same
story: link media, wireless/LLDP dashes, and switch port states.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

WIDTH = 660.0
HEIGHT = 104.0

LINK_ITEMS = [
    ("copper", "Copper"),
    ("fiber", "Fiber / 10G"),
    ("wireless", "Wireless / mesh"),
    ("lldp", "LLDP / unmanaged"),
    ("client", "Client"),
]

PORT_ITEMS = [
    ("up", "Port up"),
    ("poe", "PoE"),
    ("sfp", "SFP / fiber"),
    ("down", "Port down"),
]

LINK_COLOURS = {
    "copper": "#475569",
    "fiber": "#8b5cf6",
    "wireless": "#0ea5e9",
    "lldp": "#94a3b8",
    "client": "#64748b",
}

PORT_COLOURS = {
    "up": "#22c55e",
    "poe": "#f59e0b",
    "sfp": "#8b5cf6",
    "down": "#94a3b8",
}

LINK_DASHES = {
    "wireless": "6 4",
    "lldp": "2 4",
}

_LINK_ITEM_W = 122.0
_PORT_ITEM_W = 112.0
_ROW1_Y = 40.0
_ROW2_Y = 74.0


def emit_drawio(root: ET.Element, x: float, y: float) -> None:
    box = ET.SubElement(
        root,
        "mxCell",
        {
            "id": "legend:box",
            "value": "Legend",
            "style": (
                "rounded=1;whiteSpace=wrap;html=1;align=left;verticalAlign=top;"
                "spacingLeft=18;spacingTop=8;fillColor=#f8fafc;strokeColor=#cbd5e1;"
                "fontColor=#0f172a;fontSize=11;fontStyle=1;"
            ),
            "vertex": "1",
            "parent": "1",
            "connectable": "0",
        },
    )
    ET.SubElement(
        box,
        "mxGeometry",
        {
            "x": _num(x),
            "y": _num(y),
            "width": _num(WIDTH),
            "height": _num(HEIGHT),
            "as": "geometry",
        },
    )

    for index, (kind, label) in enumerate(LINK_ITEMS):
        item_x = 20.0 + index * _LINK_ITEM_W
        _emit_line(root, item_x, _ROW1_Y, 26.0, LINK_COLOURS[kind], LINK_DASHES.get(kind, ""))
        _emit_text(root, item_x + 32.0, _ROW1_Y, 86.0, label)

    for index, (kind, label) in enumerate(PORT_ITEMS):
        item_x = 20.0 + index * _PORT_ITEM_W
        swatch = ET.SubElement(
            root,
            "mxCell",
            {
                "id": f"legend:port:{kind}",
                "value": "",
                "style": (
                    "rounded=0;html=1;absoluteArcSize=1;"
                    f"fillColor={PORT_COLOURS[kind]};strokeColor=#0f172a;strokeWidth=0.5;"
                ),
                "vertex": "1",
                "parent": "legend:box",
                "connectable": "0",
            },
        )
        ET.SubElement(
            swatch,
            "mxGeometry",
            {
                "x": _num(item_x),
                "y": _num(_ROW2_Y),
                "width": "12",
                "height": "8",
                "as": "geometry",
            },
        )
        _emit_text(root, item_x + 18.0, _ROW2_Y, 86.0, label)


def _emit_line(
    root: ET.Element,
    x: float,
    y: float,
    width: float,
    colour: str,
    dash: str = "",
) -> None:
    style = f"endArrow=none;html=1;strokeColor={colour};strokeWidth=2;"
    if dash:
        style += f"dashed=1;dashPattern={dash};"
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"legend:link:{colour[1:]}:{_num(y)}",
            "value": "",
            "style": style,
            "edge": "1",
            "parent": "legend:box",
            "connectable": "0",
        },
    )
    geometry = ET.SubElement(
        cell, "mxGeometry", {"relative": "1", "as": "geometry"}
    )
    ET.SubElement(
        geometry,
        "mxPoint",
        {"x": _num(x), "y": _num(y + 4.0), "as": "sourcePoint"},
    )
    ET.SubElement(
        geometry,
        "mxPoint",
        {"x": _num(x + width), "y": _num(y + 4.0), "as": "targetPoint"},
    )


def _emit_text(root: ET.Element, x: float, y: float, width: float, label: str) -> None:
    slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in label).strip("-")
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"legend:text:{slug}",
            "value": label,
            "style": (
                "text;html=1;align=left;verticalAlign=middle;"
                "fontColor=#334155;fontSize=10;whiteSpace=nowrap;"
            ),
            "vertex": "1",
            "parent": "legend:box",
            "connectable": "0",
        },
    )
    ET.SubElement(
        cell,
        "mxGeometry",
        {
            "x": _num(x),
            "y": _num(y),
            "width": _num(width),
            "height": "16",
            "as": "geometry",
        },
    )


def _num(value: float) -> str:
    return f"{round(float(value), 2):g}"

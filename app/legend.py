"""Legend shared by the draw.io export and the SVG preview.

Keeping the wording and swatch colours here means both renderers tell the same
story: link media, wireless/LLDP dashes, switch port states and port roles.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from app import panels

WIDTH = 760.0
HEIGHT = 138.0

LINK_ITEMS = [
    ("copper", "Copper"),
    ("fiber", "Fiber / 10G"),
    ("wireless", "Wireless / mesh"),
    ("lldp", "LLDP / unmanaged"),
    ("client", "Client"),
    ("lag", "LAG / aggregated"),
]

PORT_ITEMS = [
    ("up", "Port up"),
    ("poe", "PoE"),
    ("sfp", "SFP / fiber"),
    ("down", "Port down"),
]

ROLE_ITEMS = [
    ("trunk", "Trunk"),
    ("vlan", "Access VLAN"),
    ("lag", "LAG member"),
    ("blocked", "STP blocked"),
    ("disabled", "Disabled"),
]

LINK_COLOURS = {
    "copper": "#475569",
    "fiber": "#8b5cf6",
    "wireless": "#0ea5e9",
    "lldp": "#94a3b8",
    "client": "#64748b",
    "lag": panels.LAG_COLOUR,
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

LINK_WIDTHS = {
    "lag": 4,
}

_LINK_ITEM_W = 120.0
_PORT_ITEM_W = 170.0
_ROLE_ITEM_W = 140.0
_ROW1_Y = 42.0
_ROW2_Y = 74.0
_ROW3_Y = 106.0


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
        _emit_line(
            root,
            kind,
            item_x,
            _ROW1_Y,
            26.0,
            LINK_COLOURS[kind],
            LINK_DASHES.get(kind, ""),
            LINK_WIDTHS.get(kind, 2),
        )
        _emit_text(root, item_x + 32.0, _ROW1_Y, 86.0, label)

    for index, (kind, label) in enumerate(PORT_ITEMS):
        item_x = 20.0 + index * _PORT_ITEM_W
        _emit_rect(
            root,
            f"legend:port:{kind}",
            item_x,
            _ROW2_Y,
            12.0,
            8.0,
            panels.port_fill(kind in ("up", "poe", "sfp"), "SFP" if kind == "sfp" else "GE", kind == "poe"),
            "#0f172a",
            0.5,
        )
        _emit_text(root, item_x + 18.0, _ROW2_Y, 86.0, label)

    for index, (kind, label) in enumerate(ROLE_ITEMS):
        item_x = 20.0 + index * _ROLE_ITEM_W
        _emit_role(root, kind, item_x, _ROW3_Y)
        _emit_text(root, item_x + 22.0, _ROW3_Y, 100.0, label)


def _emit_role(root: ET.Element, kind: str, x: float, y: float) -> None:
    if kind == "disabled":
        fill = panels.DISABLED_FILL
        stroke = panels.DISABLED_COLOUR
        dashed = "dashed=1;dashPattern=2 2;"
        width = 0.8
    else:
        fill = "#22c55e"
        stroke = panels.BLOCKED_COLOUR if kind == "blocked" else "#0f172a"
        dashed = ""
        width = 1.5 if kind == "blocked" else 0.5
    _emit_rect(
        root,
        f"legend:role:{kind}",
        x,
        y,
        14.0,
        9.0,
        fill,
        stroke,
        width,
        dashed,
    )
    if kind == "trunk":
        _emit_rect(
            root,
            "legend:role:trunk:cap",
            x,
            y,
            14.0,
            2.0,
            panels.TRUNK_COLOUR,
            panels.TRUNK_COLOUR,
            0.0,
        )
    elif kind == "vlan":
        _emit_rect(
            root,
            "legend:role:vlan:band",
            x,
            y + 6.0,
            14.0,
            3.0,
            panels.vlan_colour(20),
            panels.vlan_colour(20),
            0.0,
        )
    elif kind == "lag":
        _emit_rect(
            root,
            "legend:role:lag:band",
            x,
            y + 11.0,
            14.0,
            2.0,
            panels.LAG_COLOUR,
            panels.LAG_COLOUR,
            0.0,
        )


def _emit_rect(
    root: ET.Element,
    cell_id: str,
    x: float,
    y: float,
    width: float,
    height: float,
    fill: str,
    stroke: str,
    stroke_width: float,
    extras: str = "",
) -> None:
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": cell_id,
            "value": "",
            "style": (
                "rounded=0;html=1;absoluteArcSize=1;"
                f"fillColor={fill};strokeColor={stroke};strokeWidth={stroke_width:g};"
                f"{extras}"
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
            "height": _num(height),
            "as": "geometry",
        },
    )


def _emit_line(
    root: ET.Element,
    kind: str,
    x: float,
    y: float,
    width: float,
    colour: str,
    dash: str = "",
    stroke_width: int = 2,
) -> None:
    style = f"endArrow=none;html=1;strokeColor={colour};strokeWidth={stroke_width};"
    if dash:
        style += f"dashed=1;dashPattern={dash};"
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"legend:link:{kind}",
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

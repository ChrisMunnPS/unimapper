"""Lightweight SVG preview of the same graph (works without a draw.io instance)."""

from __future__ import annotations

import html

from app import icons, legend, panels
from app.models import Edge, Graph, Node


def _palette(theme: str) -> dict:
    dark = theme == "dark"
    return {
        "bg": "#0b1220" if dark else "#ffffff",
        "edge": {
            "copper": "#94a3b8" if dark else "#475569",
            "fiber": "#c4b5fd" if dark else "#8b5cf6",
            "wireless": "#38bdf8" if dark else "#0ea5e9",
            "lldp": "#64748b" if dark else "#94a3b8",
            "client": "#64748b" if dark else "#64748b",
        },
        "edge_label": "#cbd5e1" if dark else "#334155",
        "edge_halo": "#0b1220" if dark else "#ffffff",
        "nodes": {
            "switch": (("#1e293b", "#475569", "") if dark else ("#111827", "#0f172a", "")),
            "gateway": (("#1d4ed8", "#60a5fa", "") if dark else ("#0b5fff", "#0842b8", "")),
            "ap": (("#334155", "#94a3b8", "") if dark else ("#e2e8f0", "#475569", "")),
            "pdu": (("#1e293b", "#475569", "") if dark else ("#111827", "#0f172a", "")),
            "nvr": (("#1e293b", "#475569", "") if dark else ("#1e293b", "#0f172a", "")),
            "client": (("#1e293b", "#475569", "") if dark else ("#f8fafc", "#94a3b8", "")),
            "unmanaged": (
                ("#1e293b", "#475569", ' stroke-dasharray="5 4"')
                if dark
                else ("#f8fafc", "#94a3b8", ' stroke-dasharray="5 4"')
            ),
            "building": (("#0f172a", "#334155", "") if dark else ("#f8fafc", "#cbd5e1", "")),
            "rack": (("#111c2e", "#475569", "") if dark else ("#ffffff", "#94a3b8", "")),
            "internet": (("#1e1b4b", "#818cf8", "") if dark else ("#eef2ff", "#6366f1", "")),
        "wan_tone": {
            "ok": (("#14351f", "#4ade80") if dark else ("#f0fdf4", "#16a34a")),
            "warn": (("#3a2a0a", "#fbbf24") if dark else ("#fffbeb", "#d97706")),
            "error": (("#3a1414", "#f87171") if dark else ("#fef2f2", "#dc2626")),
        },
            "other": (("#1e293b", "#475569", "") if dark else ("#f1f5f9", "#94a3b8", "")),
        },
        "label": "#e2e8f0" if dark else "#0f172a",
        "sublabel": "#94a3b8" if dark else "#475569",
        "inside_label": "#e5e7eb",
        "inside_sub": "#cbd5e1",
        "gateway_label": "#ffffff",
        "gateway_sub": "#dbeafe",
        "accent": "#60a5fa" if dark else "#0b5fff",
        "wan_stroke": "#7dd3fc" if dark else "#075985",
        "legend_bg": "#111c2e" if dark else "#f8fafc",
        "legend_line": "#334155" if dark else "#cbd5e1",
        "legend_text": "#e2e8f0" if dark else "#334155",
    }


def emit_svg(graph: Graph, padding: float = 24, theme: str = "light") -> str:
    palette = _palette(theme)
    width = max(480, (graph.width or 480) + padding)
    if graph.legend:
        width = max(width, legend.WIDTH + 2 * padding)
    height = max(320, (graph.height or 320) + padding)
    if graph.legend:
        height += legend.HEIGHT + 16
    out: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="system-ui,Segoe UI,Roboto,sans-serif">',
        f'<rect width="100%" height="100%" fill="{palette['bg']}"/>',
        "<defs><marker id=\"arrow\" markerWidth=\"8\" markerHeight=\"8\" refX=\"6\" refY=\"4\" orient=\"auto\">"
        f'<path d="M0,0 L8,4 L0,8 z" fill="{palette['edge']['copper']}"/></marker></defs>',
    ]
    nodes = {n.id: n for n in graph.nodes}
    for edge in graph.edges:
        source, target = nodes.get(edge.source), nodes.get(edge.target)
        if source and target:
            out.append(_edge_svg(source, target, edge, palette))
    for node in graph.nodes:
        out.append(_node_svg(node, palette))
    if graph.legend:
        out.append(_legend_svg(palette, padding, (graph.height or 320) + 8))
    out.append("</svg>")
    return "".join(out)


def _legend_svg(palette: dict, x: float, y: float) -> str:
    parts = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{legend.WIDTH:.1f}" height="{legend.HEIGHT:.1f}" '
        f'rx="10" fill="{palette["legend_bg"]}" stroke="{palette["legend_line"]}"/>',
        f'<text x="{x + 18:.1f}" y="{y + 19:.1f}" font-size="11" font-weight="700" '
        f'fill="{palette["label"]}">Legend</text>',
    ]
    for index, (kind, label) in enumerate(legend.LINK_ITEMS):
        item_x = x + 20 + index * 120
        row_y = y + 42
        dash = legend.LINK_DASHES.get(kind)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        colour = legend.LINK_COLOURS.get(kind, palette["edge"].get(kind, "#475569"))
        parts.append(
            f'<line x1="{item_x:.1f}" y1="{row_y + 4:.1f}" x2="{item_x + 26:.1f}" y2="{row_y + 4:.1f}" '
            f'stroke="{colour}" stroke-width="{legend.LINK_WIDTHS.get(kind, 2)}"{dash_attr}/>'
        )
        parts.append(
            f'<text x="{item_x + 32:.1f}" y="{row_y + 8:.1f}" font-size="10" '
            f'fill="{palette["legend_text"]}">{html.escape(label)}</text>'
        )
    for index, (kind, label) in enumerate(legend.PORT_ITEMS):
        item_x = x + 20 + index * 170
        row_y = y + 74
        parts.append(
            f'<rect x="{item_x:.1f}" y="{row_y - 4:.1f}" width="12" height="8" rx="1" '
            f'fill="{legend.PORT_COLOURS[kind]}" stroke="#0f172a" stroke-width="0.5"/>'
        )
        parts.append(
            f'<text x="{item_x + 18:.1f}" y="{row_y + 4:.1f}" font-size="10" '
            f'fill="{palette["legend_text"]}">{html.escape(label)}</text>'
        )
    for index, (kind, label) in enumerate(legend.ROLE_ITEMS):
        item_x = x + 20 + index * 140
        row_y = y + 106
        parts.append(_legend_role(kind, item_x, row_y - 4))
        parts.append(
            f'<text x="{item_x + 22:.1f}" y="{row_y + 4:.1f}" font-size="10" '
            f'fill="{palette["legend_text"]}">{html.escape(label)}</text>'
        )
    return "".join(parts)


def _legend_role(kind: str, x: float, y: float) -> str:
    disabled = kind == "disabled"
    blocked = kind == "blocked"
    fill = panels.DISABLED_FILL if disabled else "#22c55e"
    stroke = panels.DISABLED_COLOUR if disabled else (
        panels.BLOCKED_COLOUR if blocked else "#0f172a"
    )
    width = 0.8 if disabled else (1.5 if blocked else 0.5)
    dash = ' stroke-dasharray="2 2"' if disabled else ""
    parts = [
        f'<rect x="{x:.1f}" y="{y:.1f}" width="14" height="9" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{width}"{dash}/>'
    ]
    if kind == "trunk":
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="14" height="2" fill="{panels.TRUNK_COLOUR}"/>'
        )
    elif kind == "vlan":
        parts.append(
            f'<rect x="{x:.1f}" y="{y + 6:.1f}" width="14" height="3" fill="{panels.vlan_colour(20)}"/>'
        )
    elif kind == "lag":
        parts.append(
            f'<rect x="{x:.1f}" y="{y + 11:.1f}" width="14" height="2" fill="{panels.LAG_COLOUR}"/>'
        )
    return "".join(parts)


def _edge_svg(source: Node, target: Node, edge: Edge, palette: dict) -> str:
    lag = str(edge.meta.get("lag") or "")
    blocked = bool(edge.meta.get("blocked"))
    if blocked:
        colour = panels.BLOCKED_COLOUR
    elif lag:
        colour = panels.LAG_COLOUR
    else:
        colour = palette["edge"].get(edge.kind, palette["edge"]["copper"])
    dash = ' stroke-dasharray="6 5"' if edge.kind in ("wireless", "lldp") else ""
    if edge.kind == "lldp":
        dash = ' stroke-dasharray="2 4"'
    if blocked:
        dash += ' stroke-dasharray="3 3"'
    stroke_width = 4 if lag else 2

    label_x = 0.0
    label_y = 0.0
    anchor = "middle"
    if abs(target.y - source.y) < 24 and abs(target.x - source.x) > 24:
        if target.x >= source.x:
            x1, y1, x2, y2 = source.right, source.y + source.height / 2, target.x, target.y + target.height / 2
        else:
            x1, y1, x2, y2 = source.x, source.y + source.height / 2, target.right, target.y + target.height / 2
        mid = (x1 + x2) / 2
        points = [(x1, y1), (mid, y1), (mid, y2), (x2, y2)]
        label_x, label_y = mid, y1 - 9
    elif target.y >= source.y:
        x1 = source.x + source.width * _fraction(source, edge.source_port)
        y1 = source.bottom
        x2 = target.x + target.width * _fraction(target, edge.target_port)
        if source.kind == "internet" and target.kind == "gateway":
            x2 = target.x + panels.GATEWAY_WAN_X + panels.GATEWAY_WAN_WIDTH / 2
        y2 = target.y
        mid = (y1 + y2) / 2
        points = [(x1, y1), (x1, mid), (x2, mid), (x2, y2)]
        if abs(x1 - x2) < 16:
            # A straight run has no horizontal segment to sit under, so put the
            # label beside the line instead of across it.
            label_x, label_y, anchor = x1 + 7, mid + 4, "start"
        else:
            # Sit in the clear corridor above the horizontal run so the label
            # never touches the link or the child cards.
            label_x, label_y = (x1 + x2) / 2, mid - 8
    else:
        x1 = source.x + source.width * _fraction(source, edge.source_port)
        y1 = source.y
        x2 = target.x + target.width * _fraction(target, edge.target_port)
        y2 = target.bottom
        mid = (y1 + y2) / 2
        points = [(x1, y1), (x1, mid), (x2, mid), (x2, y2)]
        if abs(x1 - x2) < 16:
            label_x, label_y, anchor = x1 + 7, mid + 4, "start"
        else:
            label_x, label_y = (x1 + x2) / 2, mid - 8
    path = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in points)

    label = ""
    if edge.label:
        # A filled plate keeps the text readable wherever a link passes
        # underneath, matching draw.io's labelBackgroundColor.
        text_width = max(18.0, len(edge.label) * 5.2 + 7)
        plate_x = label_x - text_width / 2 if anchor == "middle" else label_x - 2
        label = (
            f'<rect x="{plate_x:.1f}" y="{label_y - 9.5:.1f}" width="{text_width:.1f}" height="12.5" rx="2" '
            f'fill="{palette["bg"]}" fill-opacity="0.94"/>'
            f'<text x="{label_x:.1f}" y="{label_y:.1f}" font-size="9" fill="{palette['edge_label']}" '
            f'text-anchor="{anchor}" paint-order="stroke" stroke="{palette['edge_halo']}" stroke-width="2.5">'
            f"{html.escape(edge.label)}</text>"
        )
    return f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="{stroke_width}"{dash}/>{label}'


def _fraction(node: Node, idx: int | None) -> float:
    return panels.port_fraction(node.kind, node.width, len(node.ports), idx)


def _node_svg(node: Node, palette: dict) -> str:
    x, y, w, h = node.x, node.y, node.width, node.height
    fill, stroke, dash = palette["nodes"].get(node.kind, palette["nodes"]["other"])
    icon = node.meta.get("icon")
    if node.kind == "internet":
        tone = palette["nodes"]["wan_tone"].get(node.meta.get("wan_tone", ""))
        if tone:
            fill, stroke = tone

    parts: list[str] = []
    if node.kind == "ap":
        fill = "#ffffff" if icon is not None else fill
        parts.append(
            f'<circle cx="{x + w / 2:.1f}" cy="{y + h / 2:.1f}" r="{w / 2:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
        )
        if icon is None:
            parts.append(
                f'<circle cx="{x + w / 2:.1f}" cy="{y + h / 2:.1f}" r="8" fill="{palette['accent']}"/>'
            )
    elif node.kind == "internet":
        parts.append(
            f'<ellipse cx="{x + w / 2:.1f}" cy="{y + h / 2:.1f}" rx="{w / 2:.1f}" ry="{h / 2:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
        )
    else:
        radius = 3 if node.kind == "unmanaged" else 6
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{radius}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"{dash}/>'
        )

    if icon is not None:
        box_x, box_y, box_w, box_h = icons.art_box(node)
        parts.append(
            f'<image x="{x + box_x:.1f}" y="{y + box_y:.1f}" width="{box_w:.1f}" height="{box_h:.1f}" '
            f'preserveAspectRatio="xMidYMid meet" href="{icon.href}" xlink:href="{icon.href}"/>'
        )

    if node.kind == "gateway":
        parts.append(
            f'<rect x="{x + panels.GATEWAY_WAN_X:.1f}" y="{y + 10:.1f}" '
            f'width="{panels.GATEWAY_WAN_WIDTH:.1f}" height="{panels.GATEWAY_WAN_HEIGHT:.1f}" '
            f'fill="#38bdf8" stroke="{palette['wan_stroke']}"/>'
        )
        for idx, port in enumerate(node.ports[: panels.GATEWAY_LAN_PORTS], start=1):
            parts.append(_port_rect(node, port))
    elif node.kind == "switch":
        for idx, port in enumerate(node.ports, start=1):
            parts.append(_port_rect(node, port))
    elif node.kind == "nvr" and icon is None:
        for i in range(4):
            parts.append(
                f'<rect x="{x + w / 2 - 34 + i * 18:.1f}" y="{y + h / 2 - 5:.1f}" width="13" height="10" fill="#334155"/>'
            )
    elif node.kind == "pdu":
        for i in range(8):
            up = node.ports[i].up if i < len(node.ports) else False
            fill = "#22c55e" if up else "#94a3b8"
            parts.append(
                f'<rect x="{x + panels.pdu_outlet_x(i + 1):.1f}" y="{y + h - 12:.1f}" width="8" height="7" fill="{fill}"/>'
            )

    inside = node.kind in ("switch", "gateway", "pdu", "nvr")
    card = node.kind in ("client", "unmanaged")
    container = node.kind in ("building", "rack")
    label_fill, sub_fill, size = palette["label"], palette["sublabel"], 11
    label_x = x + w / 2
    anchor = "middle"
    if node.kind == "internet":
        label_y = y + h / 2 + (0 if node.sublabel else 4)
    elif container:
        label_x = x + 12
        anchor = "start"
        label_y = y + 20
        size = 12 if node.kind == "building" else 11
    elif inside:
        label_y = y + 13
        label_fill = palette["gateway_label"] if node.kind == "gateway" else palette["inside_label"]
        sub_fill = palette["gateway_sub"] if node.kind == "gateway" else palette["inside_sub"]
    elif card:
        label_y = y + h / 2 - (2 if node.sublabel else -1)
        size = 10 if node.kind == "unmanaged" else 9
    else:
        label_y = y + h + 15
    parts.append(
        f'<text x="{label_x:.1f}" y="{label_y:.1f}" font-size="{size}" font-weight="600" '
        f'fill="{label_fill}" text-anchor="{anchor}">{html.escape(node.label)}</text>'
    )
    if node.sublabel:
        if container:
            sub_y = label_y + 13
            sub_x = label_x
        else:
            sub_y = label_y + 11 if inside or node.kind == "internet" else (label_y + 9 if card else label_y + 12)
            sub_x = x + w / 2
        parts.append(
            f'<text x="{sub_x:.1f}" y="{sub_y:.1f}" font-size="8" fill="{sub_fill}" '
            f'text-anchor="{anchor}">{html.escape(node.sublabel)}</text>'
        )
    return "".join(parts)


def _port_rect(node: Node, port) -> str:
    if node.kind == "switch":
        m = panels.switch_metrics(len(node.ports))
        px = node.x + panels.switch_port_x(port.idx, int(m["ports"]))
        pw = max(4.0, m["pitch"] - 3.0)
    else:
        px = node.x + panels.gateway_port_x(port.idx)
        pw = min(12.0, panels.gateway_metrics()["pitch"] - 4.0)
    py = node.y + node.height - 12
    fill = panels.port_fill(port.up, port.media, port.poe)
    stroke = "#0f172a"
    stroke_width = 0.5
    dash = ""
    if panels.is_disabled(port):
        fill = panels.DISABLED_FILL
        stroke = panels.DISABLED_COLOUR
        dash = ' stroke-dasharray="2 2"'
    elif panels.is_blocked(port):
        stroke = panels.BLOCKED_COLOUR
        stroke_width = 1.5
    parts = [
        f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="7" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width}"{dash}/>'
    ]
    if panels.is_disabled(port):
        return "".join(parts)
    if panels.is_trunk(port):
        parts.append(
            f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="2" '
            f'fill="{panels.TRUNK_COLOUR}"/>'
        )
    if panels.is_lag(port):
        parts.append(
            f'<rect x="{px:.1f}" y="{py + 7:.1f}" width="{pw:.1f}" height="2" '
            f'fill="{panels.LAG_COLOUR}"/>'
        )
    if not panels.is_trunk(port) and port.vlan is not None and port.vlan != 1:
        parts.append(
            f'<rect x="{px:.1f}" y="{py + 5:.1f}" width="{pw:.1f}" height="2" '
            f'fill="{panels.vlan_colour(port.vlan)}"/>'
        )
    return "".join(parts)

"""Lightweight SVG preview of the same graph (works without a draw.io instance)."""

from __future__ import annotations

import html

from app import panels
from app.models import Edge, Graph, Node


def emit_svg(graph: Graph, padding: float = 24) -> str:
    width = max(480, (graph.width or 480) + padding)
    height = max(320, (graph.height or 320) + padding)
    out: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
        f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="system-ui,Segoe UI,Roboto,sans-serif">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        "<defs><marker id=\"arrow\" markerWidth=\"8\" markerHeight=\"8\" refX=\"6\" refY=\"4\" orient=\"auto\">"
        '<path d="M0,0 L8,4 L0,8 z" fill="#64748b"/></marker></defs>',
    ]
    nodes = {n.id: n for n in graph.nodes}
    for edge in graph.edges:
        source, target = nodes.get(edge.source), nodes.get(edge.target)
        if source and target:
            out.append(_edge_svg(source, target, edge))
    for node in graph.nodes:
        out.append(_node_svg(node))
    out.append("</svg>")
    return "".join(out)


def _edge_svg(source: Node, target: Node, edge: Edge) -> str:
    colour = {
        "copper": "#475569",
        "fiber": "#8b5cf6",
        "wireless": "#0ea5e9",
        "lldp": "#94a3b8",
        "client": "#64748b",
    }.get(edge.kind, "#475569")
    dash = ' stroke-dasharray="6 5"' if edge.kind in ("wireless", "lldp") else ""
    if edge.kind == "lldp":
        dash = ' stroke-dasharray="2 4"'

    if abs(target.y - source.y) < 24 and abs(target.x - source.x) > 24:
        if target.x >= source.x:
            x1, y1, x2, y2 = source.right, source.y + source.height / 2, target.x, target.y + target.height / 2
        else:
            x1, y1, x2, y2 = source.x, source.y + source.height / 2, target.right, target.y + target.height / 2
        mid = (x1 + x2) / 2
        path = f"M{x1:.1f},{y1:.1f} L{mid:.1f},{y1:.1f} L{mid:.1f},{y2:.1f} L{x2:.1f},{y2:.1f}"
    elif target.y >= source.y:
        x1 = source.x + source.width * _fraction(source, edge.source_port)
        y1 = source.bottom
        x2 = target.x + target.width / 2
        if source.kind == "internet" and target.kind == "gateway":
            x2 = target.x + panels.GATEWAY_WAN_X + panels.GATEWAY_WAN_WIDTH / 2
        y2 = target.y
        mid = (y1 + y2) / 2
        path = f"M{x1:.1f},{y1:.1f} L{x1:.1f},{mid:.1f} L{x2:.1f},{mid:.1f} L{x2:.1f},{y2:.1f}"
    else:
        x1 = source.x + source.width / 2
        y1 = source.y
        x2 = target.x + target.width / 2
        y2 = target.bottom
        mid = (y1 + y2) / 2
        path = f"M{x1:.1f},{y1:.1f} L{x1:.1f},{mid:.1f} L{x2:.1f},{mid:.1f} L{x2:.1f},{y2:.1f}"

    label = ""
    if edge.label:
        mx = (source.x + target.x) / 2 + (source.width + target.width) / 4
        my = (source.y + target.y) / 2 + (source.height + target.height) / 4 - 4
        label = (
            f'<text x="{mx:.1f}" y="{my:.1f}" font-size="9" fill="#334155" text-anchor="middle" '
            f'paint-order="stroke" stroke="#ffffff" stroke-width="3">{html.escape(edge.label)}</text>'
        )
    return f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="2"{dash}/>{label}'


def _fraction(node: Node, idx: int | None) -> float:
    return panels.port_fraction(node.kind, node.width, len(node.ports), idx)


def _node_svg(node: Node) -> str:
    x, y, w, h = node.x, node.y, node.width, node.height
    fill, stroke, dash = "#f1f5f9", "#94a3b8", ""
    if node.kind == "switch":
        fill, stroke = "#111827", "#0f172a"
    elif node.kind == "gateway":
        fill, stroke = "#0b5fff", "#0842b8"
    elif node.kind == "ap":
        fill, stroke = "#e2e8f0", "#475569"
    elif node.kind == "pdu":
        fill, stroke = "#111827", "#0f172a"
    elif node.kind == "nvr":
        fill, stroke = "#1e293b", "#0f172a"
    elif node.kind == "client":
        fill, stroke = "#f8fafc", "#94a3b8"
    elif node.kind == "unmanaged":
        fill, stroke, dash = "#f8fafc", "#94a3b8", ' stroke-dasharray="5 4"'
    elif node.kind == "internet":
        fill, stroke = "#eef2ff", "#6366f1"

    parts: list[str] = []
    if node.kind == "ap":
        parts.append(
            f'<circle cx="{x + w / 2:.1f}" cy="{y + h / 2:.1f}" r="{w / 2:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
            f'<circle cx="{x + w / 2:.1f}" cy="{y + h / 2:.1f}" r="8" fill="#0b5fff"/>'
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

    if node.kind == "gateway":
        parts.append(
            f'<rect x="{x + panels.GATEWAY_WAN_X:.1f}" y="{y + 10:.1f}" '
            f'width="{panels.GATEWAY_WAN_WIDTH:.1f}" height="{panels.GATEWAY_WAN_HEIGHT:.1f}" '
            f'fill="#38bdf8" stroke="#075985"/>'
        )
        for idx, port in enumerate(node.ports[: panels.GATEWAY_LAN_PORTS], start=1):
            parts.append(_port_rect(node, idx, port.up, port.media, port.poe))
    elif node.kind == "switch":
        for idx, port in enumerate(node.ports, start=1):
            parts.append(_port_rect(node, idx, port.up, port.media, port.poe))
    elif node.kind == "nvr":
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
    label_fill, sub_fill, size = "#0f172a", "#475569", 11
    if node.kind == "internet":
        label_y = y + h / 2 + 4
    elif inside:
        label_y = y + 13
        label_fill = "#ffffff" if node.kind == "gateway" else "#e5e7eb"
        sub_fill = "#dbeafe" if node.kind == "gateway" else "#cbd5e1"
    elif card:
        label_y = y + h / 2 - (2 if node.sublabel else -1)
        size = 10 if node.kind == "unmanaged" else 9
    else:
        label_y = y + h + 15
    parts.append(
        f'<text x="{x + w / 2:.1f}" y="{label_y:.1f}" font-size="{size}" font-weight="600" '
        f'fill="{label_fill}" text-anchor="middle">{html.escape(node.label)}</text>'
    )
    if node.sublabel and node.kind != "internet":
        sub_y = label_y + 11 if inside else (label_y + 9 if card else label_y + 12)
        parts.append(
            f'<text x="{x + w / 2:.1f}" y="{sub_y:.1f}" font-size="8" fill="{sub_fill}" '
            f'text-anchor="middle">{html.escape(node.sublabel)}</text>'
        )
    return "".join(parts)


def _port_rect(node: Node, idx: int, up: bool, media: str, poe: bool) -> str:
    if node.kind == "switch":
        m = panels.switch_metrics(len(node.ports))
        px = node.x + panels.switch_port_x(idx, int(m["ports"]))
        pw = max(4.0, m["pitch"] - 3.0)
    else:
        px = node.x + panels.gateway_port_x(idx)
        pw = min(12.0, panels.gateway_metrics()["pitch"] - 4.0)
    return (
        f'<rect x="{px:.1f}" y="{node.y + node.height - 12:.1f}" width="{pw:.1f}" height="7" '
        f'fill="{panels.port_fill(up, media, poe)}" stroke="#0f172a" stroke-width="0.5"/>'
    )

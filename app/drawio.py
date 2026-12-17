"""Emit a native, editable draw.io (``.drawio``) document.

Nodes are built from draw.io primitives: a chassis cell plus child port cells.
That means no external images, no stencil-library dependency and no licensing
questions - and edges can anchor on the drawn port positions.
"""

from __future__ import annotations

import html
import xml.etree.ElementTree as ET
from typing import Iterable

from app import __version__, icons, legend, panels
from app.graph import INTERNET_ID
from app.models import Edge, Graph, Node, Port

DRAWIO_VERSION = "32.8.0"

# Light fills for the Internet cloud, keyed by WAN health tone.
_WAN_STYLES = {
    "ok": ("#f0fdf4", "#16a34a"),
    "warn": ("#fffbeb", "#d97706"),
    "error": ("#fef2f2", "#dc2626"),
}


def emit_drawio(graph: Graph, diagram_name: str | None = None) -> str:
    """Emit a one-page draw.io document (the topology preview/export)."""
    return emit_drawio_pages([(diagram_name or graph.title or "UniFi topology", graph)])


def emit_drawio_pages(pages: Iterable[tuple[str, Graph]]) -> str:
    """Emit an ``mxfile`` with one editable page per graph.

    draw.io stores pages as sibling ``<diagram>`` elements, so adding VLAN,
    Wi-Fi and client pages needs no external references and every page remains
    editable in the same document.
    """
    page_list = list(pages)
    mxfile = ET.Element(
        "mxfile",
        {
            "host": "app.diagrams.net",
            "agent": f"UniMapper/{__version__}",
            "version": DRAWIO_VERSION,
            "type": "device",
        },
    )
    used: set[str] = set()
    for index, (name, graph) in enumerate(page_list):
        page_name = name or graph.title or f"Page {index + 1}"
        diagram_id = _unique_diagram_id(page_name, used)
        _emit_diagram(mxfile, graph, page_name, diagram_id)
    ET.indent(mxfile, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(mxfile, encoding="unicode")


def _emit_diagram(parent: ET.Element, graph: Graph, name: str, diagram_id: str) -> None:
    width = max(850, int(round(graph.width or 850)))
    content_height = max(600, int(round(graph.height or 600)))
    height = content_height + (16 + int(legend.HEIGHT) if graph.legend else 0)

    diagram = ET.SubElement(parent, "diagram", {"id": diagram_id, "name": name})
    model = ET.SubElement(
        diagram,
        "mxGraphModel",
        {
            "dx": "0",
            "dy": "0",
            "grid": "1",
            "gridSize": "10",
            "guides": "1",
            "tooltips": "1",
            "connect": "1",
            "arrows": "1",
            "fold": "1",
            "page": "1",
            "pageScale": "1",
            "pageWidth": str(width),
            "pageHeight": str(height),
            "math": "0",
            "shadow": "0",
            "background": "#ffffff",
        },
    )
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", {"id": "0"})
    ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})

    # draw.io paints cells in document order. Emit edges first so every device,
    # client and LLDP-discovered card sits above the link lines, matching the
    # SVG preview instead of letting connectors cross over the cards.
    for edge in graph.edges:
        _emit_edge(root, edge, graph)
    node_map = {node.id: node for node in graph.nodes}
    for node in graph.nodes:
        _emit_node(root, node, node_map)
    if graph.legend:
        legend_x = max(24.0, (width - legend.WIDTH) / 2)
        legend.emit_drawio(root, legend_x, content_height + 8)


def _diagram_id(title: str) -> str:
    raw = "".join(ch.lower() if ch.isalnum() else "-" for ch in (title or "topology"))
    return raw.strip("-") or "topology"


def _unique_diagram_id(title: str, used: set[str]) -> str:
    base = _diagram_id(title)
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{base}-{index}"
        index += 1
    used.add(candidate)
    return candidate


def _emit_node(root: ET.Element, node: Node, nodes: dict[str, Node]) -> None:
    label = _label_html(node)
    tooltip = _tooltip(node)
    tags = ",".join(filter(None, [node.kind, *node.meta.get("tags", [])]))
    parent = node.parent or "1"
    parent_node = nodes.get(parent) if parent != "1" else None
    x = node.x - parent_node.x if parent_node else node.x
    y = node.y - parent_node.y if parent_node else node.y
    user = ET.SubElement(
        root,
        "UserObject",
        {"id": node.id, "label": label, "tooltip": tooltip, "tags": tags},
    )
    cell = ET.SubElement(
        user,
        "mxCell",
        {
            "style": _node_style(node),
            "vertex": "1",
            "parent": parent,
        },
    )
    ET.SubElement(
        cell,
        "mxGeometry",
        {
            "x": _num(x),
            "y": _num(y),
            "width": _num(node.width),
            "height": _num(node.height),
            "as": "geometry",
        },
    )

    if icons.has_icon(node):
        _emit_icon(root, node)
    for port in node.ports:
        _emit_port(root, node, port)
    if node.kind == "gateway":
        _emit_gateway_wan(root, node)
        # LAN slots are drawn even when the controller omits the port table.
        if not node.ports:
            for idx in range(1, panels.GATEWAY_LAN_PORTS + 1):
                _emit_port(root, node, Port(idx=idx, up=False, media="GE"))
    if node.kind == "ap" and not icons.has_icon(node):
        _emit_ap_led(root, node)
    if node.kind == "nvr" and not icons.has_icon(node):
        _emit_nvr_slots(root, node)
    if node.kind == "pdu":
        if node.ports:
            for idx, port in enumerate(node.ports, start=1):
                _emit_pdu_outlet(root, node, idx, port.up)
        else:
            for idx in range(1, panels.PDU_OUTLETS + 1):
                _emit_pdu_outlet(root, node, idx, False)


def _emit_icon(root: ET.Element, node: Node) -> None:
    icon = node.meta.get("icon")
    if icon is None:
        return
    x, y, width, height = icons.art_box(node)
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"{node.id}:icon",
            "value": "",
            "style": (
                "shape=image;html=1;imageAspect=1;"
                f"image={icon.drawio_uri};"
            ),
            "vertex": "1",
            "parent": node.id,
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


def _emit_port(root: ET.Element, node: Node, port: Port) -> None:
    idx = port.idx
    if node.kind == "gateway" and idx > panels.GATEWAY_LAN_PORTS:
        return
    if node.kind == "switch":
        m = panels.switch_metrics(len(node.ports))
        x = panels.switch_port_x(idx, int(m["ports"]))
        y = node.height - 12
        w = max(4.0, m["pitch"] - 3.0)
        h = 7.0
    elif node.kind == "gateway":
        x = panels.gateway_port_x(idx)
        y = node.height - 12
        pitch = panels.gateway_metrics()["pitch"]
        w = min(12.0, pitch - 4.0)
        x += (pitch - w) / 2
        h = 7.0
    else:
        return

    fill = panels.port_fill(port.up, port.media, port.poe)
    stroke = "#0f172a"
    stroke_width = 0.5
    extras = ""
    if panels.is_disabled(port):
        fill = panels.DISABLED_FILL
        stroke = panels.DISABLED_COLOUR
        extras = "dashed=1;dashPattern=2 2;"
    elif panels.is_blocked(port):
        stroke = panels.BLOCKED_COLOUR
        stroke_width = 1.5

    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"{node.id}:p{idx}",
            "value": "",
            "style": (
                "rounded=0;html=1;absoluteArcSize=1;"
                f"fillColor={fill};strokeColor={stroke};strokeWidth={stroke_width:g};"
                f"{extras}"
            ),
            "vertex": "1",
            "parent": node.id,
            "connectable": "0",
        },
    )
    ET.SubElement(
        cell,
        "mxGeometry",
        {"x": _num(x), "y": _num(y), "width": _num(w), "height": _num(h), "as": "geometry"},
    )

    if panels.is_disabled(port):
        return
    if panels.is_trunk(port):
        _emit_port_overlay(root, node, idx, "trunk", x, y, w, 2.0, panels.TRUNK_COLOUR)
    if panels.is_lag(port):
        _emit_port_overlay(
            root, node, idx, "lag", x, y + h, w, 2.0, panels.LAG_COLOUR
        )
    if not panels.is_trunk(port) and port.vlan is not None and port.vlan != 1:
        _emit_port_overlay(
            root,
            node,
            idx,
            "vlan",
            x,
            y + h - 2.0,
            w,
            2.0,
            panels.vlan_colour(port.vlan),
        )


def _emit_port_overlay(
    root: ET.Element,
    node: Node,
    idx: int,
    suffix: str,
    x: float,
    y: float,
    width: float,
    height: float,
    colour: str,
) -> None:
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"{node.id}:p{idx}:{suffix}",
            "value": "",
            "style": (
                "rounded=0;html=1;absoluteArcSize=1;"
                f"fillColor={colour};strokeColor={colour};strokeWidth=0;"
            ),
            "vertex": "1",
            "parent": node.id,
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


def _emit_gateway_wan(root: ET.Element, node: Node) -> None:
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"{node.id}:wan",
            "value": "",
            "style": "rounded=0;html=1;fillColor=#38bdf8;strokeColor=#075985;strokeWidth=0.5;",
            "vertex": "1",
            "parent": node.id,
            "connectable": "0",
        },
    )
    ET.SubElement(
        cell,
        "mxGeometry",
        {
            "x": _num(panels.GATEWAY_WAN_X),
            "y": "10",
            "width": _num(panels.GATEWAY_WAN_WIDTH),
            "height": _num(panels.GATEWAY_WAN_HEIGHT),
            "as": "geometry",
        },
    )


def _emit_ap_led(root: ET.Element, node: Node) -> None:
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"{node.id}:led",
            "value": "",
            "style": "ellipse;html=1;fillColor=#0b5fff;strokeColor=none;",
            "vertex": "1",
            "parent": node.id,
            "connectable": "0",
        },
    )
    size = 16
    ET.SubElement(
        cell,
        "mxGeometry",
        {
            "x": _num((node.width - size) / 2),
            "y": _num((node.height - size) / 2),
            "width": str(size),
            "height": str(size),
            "as": "geometry",
        },
    )


def _emit_nvr_slots(root: ET.Element, node: Node) -> None:
    count = 4
    slot_w = 14
    gap = 6
    total = count * slot_w + (count - 1) * gap
    left = (node.width - total) / 2
    for i in range(count):
        cell = ET.SubElement(
            root,
            "mxCell",
            {
                "id": f"{node.id}:bay{i + 1}",
                "value": "",
                "style": "rounded=0;html=1;fillColor=#334155;strokeColor=#0f172a;strokeWidth=0.5;",
                "vertex": "1",
                "parent": node.id,
                "connectable": "0",
            },
        )
        ET.SubElement(
            cell,
            "mxGeometry",
            {
                "x": _num(left + i * (slot_w + gap)),
                "y": _num(node.height / 2 - 5),
                "width": str(slot_w),
                "height": "10",
                "as": "geometry",
            },
        )


def _emit_pdu_outlet(root: ET.Element, node: Node, idx: int, up: bool) -> None:
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": f"{node.id}:outlet{idx}",
            "value": "",
            "style": (
                "rounded=0;html=1;"
                f"fillColor={panels.port_fill(up)};strokeColor=#0f172a;strokeWidth=0.5;"
            ),
            "vertex": "1",
            "parent": node.id,
            "connectable": "0",
        },
    )
    ET.SubElement(
        cell,
        "mxGeometry",
        {
            "x": _num(panels.pdu_outlet_x(idx)),
            "y": _num(node.height - 12),
            "width": "8",
            "height": "7",
            "as": "geometry",
        },
    )


def _emit_edge(root: ET.Element, edge: Edge, graph: Graph) -> None:
    nodes = {n.id: n for n in graph.nodes}
    source = nodes.get(edge.source)
    target = nodes.get(edge.target)
    if not source or not target:
        return
    sx, sy, tx, ty = _anchors(source, target, edge)
    lag = str(edge.meta.get("lag") or "")
    blocked = bool(edge.meta.get("blocked"))
    if blocked:
        colour = panels.BLOCKED_COLOUR
    elif lag:
        colour = panels.LAG_COLOUR
    else:
        colour = _edge_colour(edge.kind)
    extras = _edge_extras(edge.kind)
    if blocked:
        extras += "dashed=1;dashPattern=3 3;"
    style = (
        "edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;endArrow=none;endFill=0;"
        f"strokeWidth={4 if lag else 2};fontSize=9;labelBackgroundColor=#ffffff;fontColor=#334155;"
        f"strokeColor={colour};"
        f"{extras}"
        f"exitX={sx:.4f};exitY={sy:.4f};exitDx=0;exitDy=0;"
        f"entryX={tx:.4f};entryY={ty:.4f};entryDx=0;entryDy=0;"
    )
    cell = ET.SubElement(
        root,
        "mxCell",
        {
            "id": edge.id,
            "value": edge.label or "",
            "style": style,
            "edge": "1",
            "parent": "1",
            "source": source.id,
            "target": target.id,
        },
    )
    geometry = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
    offset_x, offset_y = _edge_label_offset(source, target, edge)
    if offset_x or offset_y:
        # draw.io paints edge labels on the line by default. A pixel offset
        # lifts horizontal labels above the run and places vertical labels
        # beside it, so text never sits on top of a link.
        ET.SubElement(
            geometry,
            "mxPoint",
            {"x": _num(offset_x), "y": _num(offset_y), "as": "offset"},
        )


def _edge_label_offset(
    source: Node, target: Node, edge: Edge
) -> tuple[float, float]:
    """Perpendicular label offset for draw.io's orthogonal edge routing."""
    if edge.meta.get("horizontal"):
        return 0.0, -12.0
    dx = abs(target.x - source.x)
    dy = abs(target.y - source.y)
    if dx < 24:
        # A straight vertical uplink: put the label to the right of the line.
        return 14.0, 0.0
    if dy < 24:
        return 0.0, -12.0
    # Orthogonal routes have a horizontal middle segment, so lift the label
    # into the clear corridor above it.
    return 0.0, -12.0


def _anchors(source: Node, target: Node, edge: Edge) -> tuple[float, float, float, float]:
    if edge.meta.get("horizontal"):
        # Column pages (VLANs, Wi-Fi) always connect right-to-left, even when
        # the two cards sit at different heights.
        if source.x <= target.x:
            return 1.0, 0.5, 0.0, 0.5
        return 0.0, 0.5, 1.0, 0.5
    if source.kind == "internet" and target.kind == "gateway":
        # Land the WAN link on the blue WAN port, not the middle of the chassis.
        wan = (panels.GATEWAY_WAN_X + panels.GATEWAY_WAN_WIDTH / 2) / max(1.0, target.width)
        return 0.5, 1.0, wan, 0.0
    dx = target.x - source.x
    dy = target.y - source.y
    if abs(dy) < 24 and abs(dx) > 24:
        if dx >= 0:
            return 1.0, 0.5, 0.0, 0.5
        return 0.0, 0.5, 1.0, 0.5
    # Both ends carry their own port index: switches/routers use the parent's
    # remote port, clients use the switch port, and LLDP uses the local port.
    sx = _port_fraction(source, edge.source_port)
    tx = _port_fraction(target, edge.target_port)
    if dy >= 0:
        return sx, 1.0, tx, 0.0
    return sx, 0.0, tx, 1.0


def _port_fraction(node: Node, idx: int | None) -> float:
    if not idx:
        return 0.5
    return panels.port_fraction(node.kind, node.width, len(node.ports), idx)


def _edge_colour(kind: str) -> str:
    return {
        "copper": "#475569",
        "fiber": "#8b5cf6",
        "wireless": "#0ea5e9",
        "lldp": "#94a3b8",
        "client": "#64748b",
        "vlan": "#6366f1",
        "location": "#f59e0b",
    }.get(kind, "#475569")


def _edge_extras(kind: str) -> str:
    if kind == "wireless":
        return "dashed=1;dashPattern=6 4;"
    if kind == "lldp":
        return "dashed=1;dashPattern=2 4;"
    return ""


def _label_html(node: Node) -> str:
    name = html.escape(node.label or "")
    if node.kind in ("section", "note"):
        return name
    if node.kind == "internet":
        if not node.sublabel:
            return f"<b>{name}</b>"
        return (
            f"<b>{name}</b><br>"
            f'<font style="font-size:9px;color:#475569">{html.escape(node.sublabel)}</font>'
        )
    if node.sublabel:
        # Light text on the dark chassis, dark text on light cards.
        sub = "#cbd5e1" if node.kind in ("switch", "pdu", "nvr") else "#475569"
        if node.kind == "gateway":
            sub = "#dbeafe"
        return (
            f"<b>{name}</b><br>"
            f'<font style="font-size:9px;color:{sub}">{html.escape(node.sublabel)}</font>'
        )
    return f"<b>{name}</b>"


def _tooltip(node: Node) -> str:
    meta = node.meta or {}
    if node.kind in ("section", "note"):
        return ""
    if meta.get("tooltip"):
        return str(meta["tooltip"])
    if node.kind == "internet":
        bits = ["WAN edge"]
        if meta.get("wan_status"):
            bits.append(f"status={meta['wan_status']}")
        if meta.get("wan_ip"):
            bits.append(f"ip={meta['wan_ip']}")
        if meta.get("wan_isp"):
            bits.append(meta["wan_isp"])
        if meta.get("wan_latency") is not None:
            bits.append(f"latency={round(float(meta['wan_latency']))} ms")
        if meta.get("wan_down") is not None or meta.get("wan_up") is not None:
            down = meta.get("wan_down")
            up = meta.get("wan_up")
            bits.append(
                "throughput="
                + " / ".join(
                    part
                    for part in (
                        f"down {round(float(down))}" if down is not None else "",
                        f"up {round(float(up))}" if up is not None else "",
                    )
                    if part
                )
                + " Mbps"
            )
        return " · ".join(bits)
    if node.kind == "client":
        if meta.get("aggregate"):
            names = ", ".join(meta.get("names") or [])
            vlans = ", ".join(str(v) for v in meta.get("vlans") or [])
            if meta.get("wired", True):
                where = f"port {meta.get('port')}" if meta.get("port") else "wired"
            else:
                essids = ", ".join(meta.get("essids") or [])
                where = "wireless" + (f" on {essids}" if essids else "")
            bits = [
                f"{meta.get('count', 0)} clients {where}",
                f"VLANs {vlans}" if vlans else "",
                f"e.g. {names}" if names else "",
            ]
            return "Collapsed clients - " + " - ".join(bit for bit in bits if bit)
        bits = [f"vlan={meta.get('vlan')}" if meta.get("vlan") is not None else ""]
        if meta.get("essid"):
            bits.append(f"ssid={meta['essid']}")
        if meta.get("signal") is not None:
            bits.append(f"signal={meta['signal']} dBm")
        bits.append("wired" if meta.get("wired") else "wireless")
        return f"client {node.mac} · " + " · ".join(b for b in bits if b)
    if node.kind == "unmanaged":
        return f"LLDP neighbour {node.mac or node.label}"
    bits = [
        f"model={meta.get('model')}" if meta.get("model") else "",
        f"fw={meta.get('version')}" if meta.get("version") else "",
        f"{meta.get('panel_ports', 0)} ports",
        "online" if meta.get("online") else "offline",
    ]
    load = []
    if meta.get("cpu") is not None:
        load.append(f"{meta['cpu']:.0f}% cpu")
    if meta.get("memory") is not None:
        load.append(f"{meta['memory']:.0f}% ram")
    if load:
        bits.append(" / ".join(load))
    if meta.get("temperature") is not None:
        bits.append(f"{meta['temperature']:.0f}°C")
    if meta.get("firmware_update"):
        latest = meta.get("firmware_latest")
        bits.append(f"update {latest}" if latest else "update available")
    if meta.get("poe_budget"):
        bits.append(
            f"poe {meta.get('poe_used') or 0:.0f}/{meta['poe_budget']:.0f}W"
        )
    if meta.get("tags"):
        bits.append("tags=" + ",".join(meta["tags"]))
    ports = node.ports or []
    if ports:
        roles = panels.port_role_counts(ports)
        role_bits = []
        if roles["trunk"]:
            role_bits.append(
                f"{roles['trunk']} trunk port" + ("" if roles["trunk"] == 1 else "s")
            )
        if roles["lag"]:
            role_bits.append(
                f"{roles['lag']} LAG member" + ("" if roles["lag"] == 1 else "s")
            )
        if roles["blocked"]:
            role_bits.append(f"{roles['blocked']} STP blocked")
        if roles["disabled"]:
            role_bits.append(f"{roles['disabled']} disabled")
        if role_bits:
            bits.append(" / ".join(role_bits))
        if roles["vlans"]:
            shown = ", ".join(str(vlan) for vlan in roles["vlans"][:8])
            if len(roles["vlans"]) > 8:
                shown += ", ..."
            bits.append(f"VLANs {shown}")
        trunk_idx = [str(port.idx) for port in ports if panels.is_trunk(port)]
        if trunk_idx:
            bits.append("trunk ports " + ",".join(trunk_idx))
        lag_names = sorted({port.lag for port in ports if port.lag})
        if lag_names:
            bits.append("LAGs: " + ", ".join(lag_names))
        profiles = sorted({port.profile for port in ports if port.profile})
        if profiles:
            shown_profiles = ", ".join(profiles[:6])
            if len(profiles) > 6:
                shown_profiles += ", ..."
            bits.append("profiles " + shown_profiles)
    return f"{node.mac} · " + " · ".join(b for b in bits if b)


def _node_style(node: Node) -> str:
    base = "whiteSpace=wrap;html=1;verticalLabelPosition=bottom;verticalAlign=top;spacingTop=3;fontColor=#0f172a;"
    faceplate = "whiteSpace=wrap;html=1;align=center;verticalAlign=top;spacingTop=2;fontColor=#e5e7eb;fontSize=12;"
    if node.kind == "switch":
        return faceplate + "rounded=1;fillColor=#111827;strokeColor=#0f172a;"
    if node.kind == "gateway":
        return faceplate.replace("#e5e7eb", "#ffffff").replace("spacingTop=2", "spacingTop=4") + "rounded=1;fillColor=#0b5fff;strokeColor=#0842b8;"
    if node.kind == "ap":
        fill = "#ffffff" if icons.has_icon(node) else "#e2e8f0"
        return base + f"ellipse;fillColor={fill};strokeColor=#475569;"
    if node.kind == "pdu":
        return faceplate.replace("fontSize=12", "fontSize=11") + "rounded=1;fillColor=#111827;strokeColor=#0f172a;"
    if node.kind == "nvr":
        return faceplate.replace("fontSize=12", "fontSize=11") + "rounded=1;fillColor=#1e293b;strokeColor=#0f172a;"
    if node.kind == "vlan":
        return (
            "rounded=1;whiteSpace=wrap;html=1;fillColor=#eef2ff;strokeColor=#6366f1;"
            "strokeWidth=2;fontColor=#312e81;fontSize=11;"
        )
    if node.kind == "wlan":
        return (
            "rounded=1;whiteSpace=wrap;html=1;fillColor=#ecfeff;strokeColor=#0891b2;"
            "strokeWidth=2;fontColor=#164e63;fontSize=11;"
        )
    if node.kind == "section":
        return (
            "text;html=1;align=left;verticalAlign=middle;fillColor=none;strokeColor=none;"
            "fontColor=#0f172a;fontSize=16;fontStyle=1;"
        )
    if node.kind == "note":
        return (
            "text;html=1;align=left;verticalAlign=top;fillColor=none;strokeColor=none;"
            "fontColor=#475569;fontSize=10;whiteSpace=wrap;"
        )
    if node.kind == "inventory":
        return (
            "whiteSpace=wrap;html=1;align=left;verticalAlign=middle;spacingLeft=8;"
            "rounded=1;fillColor=#f8fafc;strokeColor=#94a3b8;fontColor=#0f172a;fontSize=9;"
        )
    if node.kind == "location":
        return (
            "rounded=1;whiteSpace=wrap;html=1;fillColor=#fff7ed;strokeColor=#f59e0b;"
            "strokeWidth=2;fontColor=#7c2d12;fontSize=11;"
        )
    if node.kind in ("building", "rack"):
        # A real draw.io container: children use parent-relative geometry and
        # move with the box. Buildings get a softer fill than racks.
        fill, stroke = ("#f8fafc", "#cbd5e1") if node.kind == "building" else ("#ffffff", "#94a3b8")
        return (
            "rounded=1;whiteSpace=wrap;html=1;container=1;collapsible=0;"
            "recursiveResize=0;"
            f"fillColor={fill};strokeColor={stroke};fontColor=#0f172a;"
            "verticalAlign=top;align=left;spacingLeft=12;spacingTop=6;fontSize=11;"
        )
    if node.kind == "client":
        return "whiteSpace=wrap;html=1;align=center;verticalAlign=middle;rounded=1;fillColor=#f8fafc;strokeColor=#94a3b8;fontColor=#0f172a;fontSize=9;"
    if node.kind == "internet":
        fill, stroke = _WAN_STYLES.get((node.meta or {}).get("wan_tone", ""), ("#eef2ff", "#6366f1"))
        return (
            f"shape=cloud;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};"
            "fontColor=#0f172a;fontSize=11;"
        )
    if node.kind == "unmanaged":
        return "whiteSpace=wrap;html=1;align=center;verticalAlign=middle;rounded=0;dashed=1;dashPattern=5 4;fillColor=#f8fafc;strokeColor=#94a3b8;fontColor=#0f172a;fontSize=10;"
    return "whiteSpace=wrap;html=1;align=center;verticalAlign=middle;rounded=1;fillColor=#f1f5f9;strokeColor=#94a3b8;fontColor=#0f172a;"


def _num(value: float) -> str:
    return f"{round(float(value), 2):g}"


def node_ids(graph: Graph) -> Iterable[str]:
    return (n.id for n in graph.nodes)

"""Turn a Snapshot into a filtered, drawable graph with stable cell IDs."""

from __future__ import annotations

import hashlib
import re
from collections import deque
from dataclasses import dataclass
from typing import Optional

from app import catalog, panels
from app.models import Device, Edge, Graph, Node, Port, Snapshot

INTERNET_ID = "n:internet"


@dataclass
class Filters:
    clients: str = "wired"  # all | wired | none
    hide_offline: bool = True
    unmanaged: bool = True
    max_clients: int = 60
    vlan: Optional[int] = None
    labels: str = "ports"  # ports | speeds | none
    focus: str = ""
    # Show the attachment port next to the IP on device/client cards, and
    # keep it off the connection line.
    ports_on_devices: bool = True

    def normalised(self) -> "Filters":
        clients = self.clients if self.clients in ("all", "wired", "none") else "wired"
        labels = self.labels if self.labels in ("ports", "speeds", "none") else "ports"
        return Filters(
            clients=clients,
            hide_offline=self.hide_offline,
            unmanaged=self.unmanaged,
            max_clients=max(0, min(500, int(self.max_clients))),
            vlan=self.vlan,
            labels=labels,
            focus=(self.focus or "").strip(),
            ports_on_devices=bool(self.ports_on_devices),
        )


def slug(value: str) -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value or "unknown"


def device_id(mac: str) -> str:
    return f"n:dev:{slug(mac)}"


def client_id(mac: str) -> str:
    return f"n:client:{slug(mac)}"


def _edge_id(*parts: object) -> str:
    raw = "|".join(str(p) for p in parts)
    return "e:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:14]


def _port(dev: Device, idx: Optional[int]) -> Optional[Port]:
    if not idx:
        return None
    for port in dev.ports:
        if port.idx == idx:
            return port
    return None


def _label_for_device(dev: Device) -> str:
    return dev.name or dev.model_name or dev.mac


def _device_node(dev: Device, ports_on_devices: bool = True) -> Node:
    family = dev.family or catalog.family_for(dev.model, dev.type)
    kind = family if family in ("gateway", "switch", "ap", "pdu", "nvr") else "other"
    if kind == "gateway":
        m = panels.gateway_metrics()
        width, height = m["width"], m["height"]
    elif kind == "switch":
        if dev.ports:
            m = panels.switch_metrics(len(dev.ports))
            width, height = m["width"], m["height"]
        else:
            width, height = 150.0, panels.SWITCH_HEIGHT
    elif kind == "ap":
        width = height = panels.AP_SIZE
    elif kind == "pdu":
        width, height = panels.PDU_WIDTH, panels.PDU_HEIGHT
    elif kind == "nvr":
        width, height = panels.NVR_WIDTH, panels.NVR_HEIGHT
    else:
        width, height = panels.OTHER_WIDTH, panels.OTHER_HEIGHT

    sublabel = dev.ip or ""
    if (
        ports_on_devices
        and dev.uplink
        and dev.uplink.type != "wireless"
        and dev.uplink.port_idx
    ):
        # The port on this device that carries its uplink.
        port = f"Port {dev.uplink.port_idx}"
        sublabel = f"{sublabel} · {port}" if sublabel else port

    return Node(
        id=device_id(dev.mac),
        kind=kind,
        label=_label_for_device(dev),
        sublabel=sublabel,
        width=width,
        height=height,
        mac=dev.mac.lower(),
        ports=list(dev.ports),
        meta={
            "family": family,
            "model": dev.model,
            "model_name": dev.model_name,
            "version": dev.version,
            "online": dev.online,
            "tags": list(dev.tags),
            "panel_ports": len(dev.ports),
            "uplink_type": dev.uplink.type if dev.uplink else "",
            "cpu": dev.cpu,
            "memory": dev.memory,
            "temperature": dev.temperature,
            "poe_used": dev.poe_used,
            "poe_budget": dev.poe_budget,
            "firmware_latest": dev.firmware_latest,
            "firmware_update": dev.firmware_update,
        },
    )


def _uplink_label(
    dev: Device,
    parent: Device,
    labels: str,
    uplink_type: str,
    rssi: Optional[int],
    ports_on_devices: bool = True,
) -> str:
    if uplink_type == "wireless":
        return "Wireless" + (f" · {rssi} dBm" if rssi is not None else "")
    if labels == "none":
        return ""
    idx = dev.uplink.remote_port if dev.uplink else None
    port = _port(parent, idx) if idx else None
    parts: list[str] = []
    if labels == "ports" and idx and not ports_on_devices:
        parts.append(f"Port {idx}")
    speed = port.speed if port and port.speed else (dev.uplink.speed if dev.uplink else 0)
    if labels in ("ports", "speeds"):
        label = panels.speed_label(speed)
        if label:
            parts.append(label)
    if labels == "ports" and port and port.poe:
        parts.append("PoE")
    return " · ".join(parts)


def build_graph(snapshot: Snapshot, filters: Filters | None = None) -> Graph:
    filters = (filters or Filters()).normalised()
    warnings = list(snapshot.warnings)

    devices = [d for d in snapshot.devices if (not filters.hide_offline or d.online)]
    devices.sort(key=lambda d: (catalog.family_rank(d.family), (d.name or d.mac).lower()))

    nodes: dict[str, Node] = {}
    for dev in devices:
        node = _device_node(dev, filters.ports_on_devices)
        nodes[node.id] = node

    edges: list[Edge] = []
    dev_by_mac = {d.mac.lower(): d for d in devices}
    node_by_mac = {n.mac: n for n in nodes.values() if n.mac}

    gateways = [n for n in nodes.values() if n.kind == "gateway"]
    if gateways:
        nodes[INTERNET_ID] = Node(
            id=INTERNET_ID,
            kind="internet",
            label="Internet",
            width=panels.INTERNET_WIDTH,
            height=panels.INTERNET_HEIGHT,
        )
        for gw in gateways:
            edges.append(
                Edge(
                    id=_edge_id(INTERNET_ID, gw.id, "wan"),
                    source=INTERNET_ID,
                    target=gw.id,
                    label="WAN" if filters.labels != "none" else "",
                    kind="copper",
                )
            )

    for dev in devices:
        node = nodes[device_id(dev.mac)]
        uplink = dev.uplink
        if not uplink or not uplink.parent_mac:
            continue
        parent = dev_by_mac.get(uplink.parent_mac.lower())
        if not parent:
            continue
        parent_node = node_by_mac.get(parent.mac.lower())
        if not parent_node:
            continue
        uplink_type = "wireless" if uplink.type == "wireless" else "wired"
        # `port_idx` is the child's local port. The parent side comes from the
        # controller as `uplink_remote_port`, or from the parent's LLDP table.
        remote_idx = uplink.remote_port
        if not remote_idx:
            for neighbor in parent.lldp:
                if neighbor.mac and neighbor.mac.lower() == dev.mac.lower() and neighbor.local_port:
                    remote_idx = neighbor.local_port
                    break
        parent_port = _port(parent, remote_idx) if remote_idx else None
        if uplink_type == "wireless":
            kind = "wireless"
        elif parent_port and (
            "SFP" in (parent_port.media or "").upper()
            or "FIBER" in (parent_port.media or "").upper()
            or (parent_port.speed or 0) >= 10000
        ):
            kind = "fiber"
        else:
            kind = "copper"
        edges.append(
            Edge(
                id=_edge_id(parent.mac, dev.mac, remote_idx or uplink.port_idx, kind),
                source=parent_node.id,
                target=node.id,
                label=_uplink_label(
                    dev,
                    parent,
                    filters.labels,
                    uplink_type,
                    uplink.rssi,
                    filters.ports_on_devices,
                ),
                kind=kind,
                source_port=remote_idx,
                target_port=uplink.port_idx,
            )
        )

    if filters.unmanaged:
        for dev in devices:
            source = nodes.get(device_id(dev.mac))
            if not source:
                continue
            for neighbor in dev.lldp:
                key = neighbor.mac or neighbor.name
                if not key:
                    continue
                if neighbor.mac and neighbor.mac.lower() in dev_by_mac:
                    continue
                nid = f"n:unmanaged:{slug(key)}"
                if nid not in nodes:
                    nodes[nid] = Node(
                        id=nid,
                        kind="unmanaged",
                        label=neighbor.name or "Unmanaged",
                        sublabel=neighbor.mac,
                        width=panels.UNMANAGED_WIDTH,
                        height=panels.UNMANAGED_HEIGHT,
                        mac=(neighbor.mac or "").lower(),
                        meta={"family": "unmanaged", "online": True},
                    )
                label_parts = []
                if filters.labels != "none":
                    if filters.labels == "ports" and neighbor.local_port:
                        label_parts.append(f"Port {neighbor.local_port}")
                    if neighbor.port:
                        label_parts.append(neighbor.port)
                edges.append(
                    Edge(
                        id=_edge_id(source.id, nid, neighbor.local_port, "lldp"),
                        source=source.id,
                        target=nid,
                        label=" · ".join(label_parts),
                        kind="lldp",
                        source_port=neighbor.local_port,
                    )
                )

    # Clients -----------------------------------------------------------------
    pool = [c for c in snapshot.clients if (not filters.hide_offline or c.online)]
    if filters.clients == "none":
        pool = []
    elif filters.clients == "wired":
        pool = [c for c in pool if c.wired]
    if filters.vlan is not None:
        pool = [c for c in pool if c.vlan == filters.vlan]
    pool.sort(key=lambda c: (not c.wired, (c.hostname or c.ip or c.mac).lower()))
    shown = pool[: filters.max_clients]
    hidden_clients = len(pool) - len(shown)
    unattached = 0

    for client in shown:
        source_mac = client.switch_mac if client.wired else ""
        source = node_by_mac.get((source_mac or "").lower())
        if not source and client.ap_mac:
            source_mac = client.ap_mac
            source = node_by_mac.get(client.ap_mac.lower())
        if not source:
            unattached += 1
            continue
        wired_edge = bool(client.wired and client.switch_mac and source.mac == client.switch_mac.lower())
        edge_kind = "client" if wired_edge else "wireless"
        if filters.labels == "none":
            label = ""
        elif edge_kind == "wireless":
            label = f"{client.signal} dBm" if client.signal is not None else "WiFi"
        elif filters.ports_on_devices:
            label = ""
        else:
            label = f"Port {client.switch_port}" if client.switch_port else ""
        nid = client_id(client.mac)
        sublabel = client.ip or ""
        if filters.ports_on_devices and client.wired and client.switch_port:
            port = f"Port {client.switch_port}"
            sublabel = f"{sublabel} · {port}" if sublabel else port
        nodes[nid] = Node(
            id=nid,
            kind="client",
            label=client.hostname or client.mac,
            sublabel=sublabel,
            width=panels.CLIENT_WIDTH,
            height=panels.CLIENT_HEIGHT,
            mac=client.mac.lower(),
            meta={
                "family": "client",
                "wired": client.wired,
                "essid": client.essid,
                "signal": client.signal,
                "vlan": client.vlan,
                "online": client.online,
            },
        )
        edges.append(
            Edge(
                id=_edge_id(source.id, nid, client.switch_port, edge_kind),
                source=source.id,
                target=nid,
                label=label,
                kind=edge_kind,
                source_port=client.switch_port if edge_kind == "client" else None,
            )
        )

    if hidden_clients:
        warnings.append(f"{hidden_clients} client(s) hidden by the max-clients limit.")
    if unattached:
        warnings.append(f"{unattached} client(s) skipped because their parent device was not in the diagram.")

    graph = Graph(
        title=snapshot.site_name or snapshot.site,
        nodes=list(nodes.values()),
        edges=edges,
        warnings=warnings,
    )

    if filters.focus:
        graph = _apply_focus(graph, filters.focus, warnings)

    graph.stats = {
        "nodes": len(graph.nodes),
        "edges": len(graph.edges),
        "devices": sum(1 for n in graph.nodes if n.kind not in ("client", "unmanaged", "internet")),
        "clients": sum(1 for n in graph.nodes if n.kind == "client"),
        "hidden_clients": hidden_clients,
        "unattached_clients": unattached,
    }
    return graph


def _apply_focus(graph: Graph, focus: str, warnings: list[str]) -> Graph:
    target = None
    needle = focus.lower()
    for node in graph.nodes:
        if node.id.lower() == needle or node.mac == needle:
            target = node
            break
    if target is None:
        for node in graph.nodes:
            if needle in (node.label or "").lower() or needle in (node.sublabel or "").lower():
                target = node
                break
    if target is None:
        warnings.append(f'Focus "{focus}" did not match a node; showing the whole diagram.')
        return graph

    adj: dict[str, set[str]] = {}
    for edge in graph.edges:
        adj.setdefault(edge.source, set()).add(edge.target)
        adj.setdefault(edge.target, set()).add(edge.source)

    roots = {n.id for n in graph.nodes if n.kind == "internet"}
    if not roots:
        roots = {n.id for n in graph.nodes if n.kind == "gateway"}
    # Walk from the focused node to the nearest root.
    parent: dict[str, Optional[str]] = {target.id: None}
    queue = deque([target.id])
    found: Optional[str] = None
    while queue:
        current = queue.popleft()
        if current in roots:
            found = current
            break
        for neighbour in sorted(adj.get(current, ())):
            if neighbour not in parent:
                parent[neighbour] = current
                queue.append(neighbour)

    ancestors: set[str] = set()
    if found:
        cursor: Optional[str] = found
        while cursor is not None:
            ancestors.add(cursor)
            cursor = parent.get(cursor)

    # Everything below the focused node, without crossing back through the
    # ancestor path (which would pull in unrelated siblings).
    descendants: set[str] = set()
    stack = [target.id]
    while stack:
        current = stack.pop()
        for neighbour in adj.get(current, ()):
            if neighbour in ancestors or neighbour in descendants or neighbour == target.id:
                continue
            descendants.add(neighbour)
            stack.append(neighbour)

    keep = ancestors | descendants | {target.id}
    graph.nodes = [n for n in graph.nodes if n.id in keep]
    graph.edges = [e for e in graph.edges if e.source in keep and e.target in keep]
    return graph

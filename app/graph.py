"""Turn a Snapshot into a filtered, drawable graph with stable cell IDs."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Iterable, Optional

from app import catalog, health, panels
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
    # Per-device and per-port exclusions. MACs are canonicalised and values
    # are de-duplicated/sorted so the save scope stays stable.
    exclude_devices: list[str] = field(default_factory=list)
    hide_ports: list[str] = field(default_factory=list)  # "mac:port"
    collapse_ports: list[str] = field(default_factory=list)  # "mac:port"
    legend: bool = True

    def normalised(self) -> "Filters":
        clients = self.clients if self.clients in ("all", "wired", "none") else "wired"
        labels = self.labels if self.labels in ("ports", "speeds", "none") else "ports"
        hide_ports = parse_port_keys(self.hide_ports)
        collapse_ports = [key for key in parse_port_keys(self.collapse_ports) if key not in hide_ports]
        return Filters(
            clients=clients,
            hide_offline=self.hide_offline,
            unmanaged=self.unmanaged,
            max_clients=max(0, min(500, int(self.max_clients))),
            vlan=self.vlan,
            labels=labels,
            focus=(self.focus or "").strip(),
            ports_on_devices=bool(self.ports_on_devices),
            exclude_devices=parse_device_macs(self.exclude_devices),
            hide_ports=hide_ports,
            collapse_ports=collapse_ports,
            legend=bool(self.legend),
        )


def canonical_mac(value: str) -> str:
    """Normalise MAC spellings to lower-case colon pairs when possible."""
    raw = re.sub(r"[^0-9a-f]", "", (value or "").lower())
    if len(raw) == 12:
        return ":".join(raw[i : i + 2] for i in range(0, 12, 2))
    return (value or "").strip().lower()


def parse_device_macs(values: Iterable[str] | str) -> list[str]:
    if isinstance(values, str):
        values = values.split(",")
    found = {canonical_mac(item) for item in values if (item or "").strip()}
    found.discard("")
    return sorted(found)


def parse_port_keys(values: Iterable[str] | str) -> list[str]:
    if isinstance(values, str):
        values = values.split(",")
    keys: set[str] = set()
    for item in values:
        text = (item or "").strip().lower()
        if not text:
            continue
        mac, _, port = text.rpartition(":")
        if not port.isdigit():
            mac, _, port = text.rpartition("/")
        if not mac or not port.isdigit():
            continue
        index = int(port)
        if 1 <= index <= 4096:
            keys.add(f"{canonical_mac(mac)}:{index}")
    return sorted(keys)


def slug(value: str) -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value or "unknown"


# UniFi device tags are free-form, so location grouping uses a small, explicit
# convention rather than guessing from names. ``building:HQ``/``bldg:HQ`` and
# ``rack:R12`` (colon or slash) are recognised; every other tag is ignored.
_GROUP_TAG = re.compile(r"^(building|bldg|rack)\s*[:/]\s*(.+)$", re.IGNORECASE)


def group_tags(tags: Iterable[str]) -> list[tuple[str, str]]:
    """Return ``(kind, name)`` pairs parsed from UniFi device tags."""
    found: dict[tuple[str, str], tuple[str, str]] = {}
    for raw in tags or ():
        match = _GROUP_TAG.match((raw or "").strip())
        if not match:
            continue
        kind = "building" if match.group(1).lower() in ("building", "bldg") else "rack"
        name = match.group(2).strip()
        if not name:
            continue
        key = (kind, slug(name))
        found.setdefault(key, (kind, name))
    return sorted(found.values(), key=lambda item: (item[0] != "building", item[1].lower()))


def group_id(kind: str, name: str) -> str:
    return f"n:location:{kind}:{slug(name)}"


def device_id(mac: str) -> str:
    return f"n:dev:{slug(mac)}"


def client_id(mac: str) -> str:
    return f"n:client:{slug(mac)}"


def _edge_id(*parts: object) -> str:
    raw = "|".join(str(p) for p in parts)
    return "e:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:14]


def edge_id(*parts: object) -> str:
    """Stable, page-local edge id for extra diagram pages."""
    return _edge_id(*parts)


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
    lag: str = "",
) -> str:
    if uplink_type == "wireless":
        return "Wireless" + (f" · {rssi} dBm" if rssi is not None else "")
    if labels == "none":
        return ""
    idx = dev.uplink.remote_port if dev.uplink else None
    port = _port(parent, idx) if idx else None
    parts: list[str] = []
    if lag:
        parts.append(lag if lag.upper().startswith("LAG") else f"LAG {lag}")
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


def _excluded_device_macs(devices: Iterable[Device], requested: Iterable[str]) -> set[str]:
    """Expand requested device exclusions to their downstream subtree.

    Removing a switch or AP while leaving its children on the canvas would
    produce disconnected nodes, so hiding a device hides everything behind it.
    """
    roots = {canonical_mac(mac) for mac in requested}
    roots.discard("")
    if not roots:
        return set()
    children: dict[str, list[str]] = defaultdict(list)
    for device in devices:
        if device.uplink and device.uplink.parent_mac:
            children[canonical_mac(device.uplink.parent_mac)].append(canonical_mac(device.mac))
    excluded = set(roots)
    stack = list(roots)
    while stack:
        for child in children.get(stack.pop(), ()):
            if child not in excluded:
                excluded.add(child)
                stack.append(child)
    return excluded


def device_scope(snapshot: Snapshot, filters: Filters | None = None) -> tuple[list[Device], set[str]]:
    """Devices visible in the current scope plus the MACs excluded by filters.

    Extra diagram pages use the same scope as the topology page so hiding a
    device (and its downstream subtree) also removes it from VLAN and Wi-Fi
    pages.
    """
    filters = (filters or Filters()).normalised()
    excluded = _excluded_device_macs(snapshot.devices, filters.exclude_devices)
    devices = [
        d
        for d in snapshot.devices
        if (not filters.hide_offline or d.online) and canonical_mac(d.mac) not in excluded
    ]
    devices.sort(key=lambda d: (catalog.family_rank(d.family), (d.name or d.mac).lower()))
    return devices, excluded


def build_graph(snapshot: Snapshot, filters: Filters | None = None) -> Graph:
    filters = (filters or Filters()).normalised()
    warnings = list(snapshot.warnings)

    devices, excluded = device_scope(snapshot, filters)
    hidden_devices = sum(1 for d in snapshot.devices if canonical_mac(d.mac) in excluded)

    nodes: dict[str, Node] = {}
    for dev in devices:
        node = _device_node(dev, filters.ports_on_devices)
        nodes[node.id] = node

    edges: list[Edge] = []
    dev_by_mac = {d.mac.lower(): d for d in devices}
    node_by_mac = {n.mac: n for n in nodes.values() if n.mac}

    gateways = [n for n in nodes.values() if n.kind == "gateway"]
    if gateways:
        wan = health.wan_summary(snapshot)
        wan_bits: list[str] = []
        if wan.get("ip"):
            wan_bits.append(str(wan["ip"]))
        if wan.get("latency") is not None:
            wan_bits.append(f"{round(float(wan['latency']))} ms")
        nodes[INTERNET_ID] = Node(
            id=INTERNET_ID,
            kind="internet",
            label="Internet",
            sublabel=" · ".join(wan_bits),
            width=panels.INTERNET_WIDTH,
            height=panels.INTERNET_HEIGHT,
            meta={
                "wan_tone": wan.get("tone", ""),
                "wan_status": wan.get("status", ""),
                "wan_ip": wan.get("ip", ""),
                "wan_isp": wan.get("isp", ""),
                "wan_latency": wan.get("latency"),
                "wan_down": wan.get("down"),
                "wan_up": wan.get("up"),
            },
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
        child_port = _port(dev, uplink.port_idx) if uplink.port_idx else None
        lag = (
            uplink.lag
            or (child_port.lag if child_port else "")
            or (parent_port.lag if parent_port else "")
        )
        blocked = any(
            panels.is_blocked(port)
            for port in (child_port, parent_port)
            if port is not None
        )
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
                    lag,
                ),
                kind=kind,
                source_port=remote_idx,
                target_port=uplink.port_idx,
                meta={"lag": lag, "blocked": blocked},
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
    pool.sort(key=lambda c: (not c.wired, (c.display_name or c.ip or c.mac).lower()))

    hide_ports = set(filters.hide_ports)
    collapse_ports = set(filters.collapse_ports)
    groups: dict[str, list] = defaultdict(list)
    individual = []
    hidden_by_port = 0
    for client in pool:
        key = ""
        if client.wired and client.switch_mac and client.switch_port:
            key = f"{canonical_mac(client.switch_mac)}:{client.switch_port}"
        if key and key in hide_ports:
            hidden_by_port += 1
            continue
        if key and key in collapse_ports:
            groups[key].append(client)
            continue
        individual.append(client)

    shown = individual[: filters.max_clients]
    overflow = individual[filters.max_clients:]
    hidden_by_limit = 0
    auto_aggregated = 0
    auto_groups = 0

    def group_key(client) -> str:
        if client.wired and client.switch_mac:
            return f"{canonical_mac(client.switch_mac)}:{client.switch_port or ''}"
        if not client.wired and client.ap_mac:
            return f"{canonical_mac(client.ap_mac)}:wifi"
        return ""

    # Clients past the limit are not dropped: they collapse into one card per
    # attachment port (or per AP for Wi-Fi), so a busy port stays readable and
    # the inventory page still lists every client.
    for client in overflow:
        key = group_key(client)
        if not key:
            hidden_by_limit += 1
            continue
        groups[key].append(client)
        auto_aggregated += 1
    auto_groups = len(
        {
            group_key(client)
            for client in overflow
            if group_key(client)
        }
    )
    unattached = 0

    # Two devices can genuinely share a name (a VM and a physical box, or a
    # stale controller record). Aliases win over DHCP hostnames; when the
    # resulting display names still collide, tell them apart in the diagram
    # instead of showing two identical labels, and warn the operator.
    hostname_groups: dict[str, list] = defaultdict(list)
    for client in pool:
        name = client.display_name
        if name:
            hostname_groups[name.lower()].append(client)
    duplicate_names = {
        name: members for name, members in hostname_groups.items() if len(members) > 1
    }

    def client_label(client) -> str:
        name = client.display_name
        if not name:
            return client.mac
        if name.lower() not in duplicate_names:
            return name
        if client.ip:
            suffix = client.ip.rsplit(".", 1)[-1]
        else:
            suffix = canonical_mac(client.mac)[-5:]
        return f"{name} ({suffix})"

    for key in sorted(groups):
        members = groups[key]
        first = members[0]
        wireless = not first.wired
        source_mac = first.ap_mac if wireless else first.switch_mac
        source = node_by_mac.get(canonical_mac(source_mac))
        if not source:
            unattached += len(members)
            continue
        port = None if wireless else first.switch_port
        vlans = sorted({member.vlan for member in members if member.vlan is not None})
        essids = sorted({member.essid for member in members if member.essid})
        count = len(members)
        if wireless:
            sublabel = "Wireless"
            if len(essids) == 1:
                sublabel += f" · {essids[0]}"
            elif len(essids) > 1:
                sublabel += f" · {len(essids)} SSIDs"
            if len(vlans) == 1:
                sublabel += f" · VLAN {vlans[0]}"
            nid = f"n:agg:{slug(source_mac)}:wifi"
            edge_kind = "wireless"
            edge_label = "" if filters.labels == "none" else "WiFi"
            source_port = None
        else:
            sublabel = f"Port {port}" if port else "Wired"
            if len(vlans) == 1:
                sublabel = f"{sublabel} · VLAN {vlans[0]}"
            elif len(vlans) > 1:
                sublabel = f"{sublabel} · {len(vlans)} VLANs"
            nid = f"n:agg:{slug(source_mac)}:{port or 'wired'}"
            edge_kind = "client"
            edge_label = (
                "" if filters.ports_on_devices or filters.labels == "none" else f"Port {port}"
            )
            source_port = port
        nodes[nid] = Node(
            id=nid,
            kind="client",
            label=f"{count} client" + ("" if count == 1 else "s"),
            sublabel=sublabel,
            width=panels.CLIENT_WIDTH,
            height=panels.CLIENT_HEIGHT,
            meta={
                "family": "client",
                "wired": not wireless,
                "aggregate": True,
                "count": count,
                "port": port,
                "vlans": vlans,
                "essids": essids,
                "essid": essids[0] if len(essids) == 1 else "",
                "online": any(member.online for member in members),
                "names": [member.display_name or member.ip or member.mac for member in members[:6]],
                "search_names": [
                    name
                    for member in members
                    for name in (member.alias, member.hostname)
                    if name
                ],
            },
        )
        edges.append(
            Edge(
                id=_edge_id(source.id, nid, port, edge_kind),
                source=source.id,
                target=nid,
                label=edge_label,
                kind=edge_kind,
                source_port=source_port,
            )
        )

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
            label=client_label(client),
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
                "search_names": [
                    name for name in (client.alias, client.hostname) if name
                ],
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

    if auto_aggregated:
        warnings.append(
            f"{auto_aggregated} client{'s' if auto_aggregated != 1 else ''} grouped into "
            f"{auto_groups} attachment card{'s' if auto_groups != 1 else ''} to stay within the "
            "max-clients limit. They still appear individually on the Clients page."
        )
    if hidden_by_limit:
        warnings.append(
            f"{hidden_by_limit} client{'s' if hidden_by_limit != 1 else ''} hidden by the max-clients limit."
        )
    if hidden_by_port:
        warnings.append(
            f"{hidden_by_port} client{'s' if hidden_by_port != 1 else ''} hidden by port filters."
        )
    if hidden_devices:
        warnings.append(
            f"{hidden_devices} device{'s' if hidden_devices != 1 else ''} hidden by device filters "
            "(including downstream devices)."
        )
    if unattached:
        warnings.append(
            f"{unattached} client{'s' if unattached != 1 else ''} skipped because their parent device was not in the diagram."
        )
    if duplicate_names:
        names = sorted(duplicate_names)
        detail = ", ".join(
            f'"{duplicate_names[name][0].display_name}" x{len(duplicate_names[name])}'
            for name in names[:3]
        )
        if len(names) > 3:
            detail += f" and {len(names) - 3} more"
        warnings.append(
            f"{len(names)} client name{'s' if len(names) != 1 else ''} used by more than one client "
            f"({detail}). They are separate MAC addresses, so both may be real devices; a "
            "controller can also hold a stale DHCP hostname for a reused address. "
            "Verify them in your UniFi console and remove any stale client record."
        )

    graph = Graph(
        title=snapshot.site_name or snapshot.site,
        nodes=list(nodes.values()),
        edges=edges,
        warnings=warnings,
        legend=filters.legend,
    )

    if filters.focus:
        graph = _apply_focus(graph, filters.focus, warnings)

    device_nodes = [
        n for n in graph.nodes if n.kind not in ("client", "unmanaged", "internet", "legend")
    ]
    client_nodes = [n for n in graph.nodes if n.kind == "client"]
    clients = sum(
        int(n.meta.get("count", 1)) if n.meta.get("aggregate") else 1 for n in client_nodes
    )
    collapsed_groups = sum(1 for n in client_nodes if n.meta.get("aggregate"))
    collapsed_clients = sum(
        int(n.meta.get("count", 0)) for n in client_nodes if n.meta.get("aggregate")
    )
    wired_clients = sum(
        (int(n.meta.get("count", 1)) if n.meta.get("aggregate") else 1)
        for n in client_nodes
        if n.meta.get("wired")
    )
    by_family: dict[str, int] = {}
    for node in device_nodes:
        by_family[node.kind] = by_family.get(node.kind, 0) + 1
    port_roles = panels.port_role_counts(
        port
        for node in graph.nodes
        if node.kind in ("switch", "gateway")
        for port in node.ports
    )
    graph.stats = {
        "nodes": len(graph.nodes),
        "edges": len(graph.edges),
        "devices": len(device_nodes),
        "clients": clients,
        "client_cards": len(client_nodes),
        "wired_clients": wired_clients,
        "wireless_clients": clients - wired_clients,
        "unmanaged": sum(1 for n in graph.nodes if n.kind == "unmanaged"),
        "online_devices": sum(1 for n in device_nodes if n.meta.get("online")),
        "offline_devices": sum(1 for n in device_nodes if not n.meta.get("online")),
        "by_family": by_family,
        "vlan_count": len(port_roles["vlans"]),
        "vlans": port_roles["vlans"],
        "trunk_ports": port_roles["trunk"],
        "lag_ports": port_roles["lag"],
        "blocked_ports": port_roles["blocked"],
        "disabled_ports": port_roles["disabled"],
        "collapsed_groups": collapsed_groups,
        "collapsed_clients": collapsed_clients,
        "auto_aggregated": auto_aggregated,
        "auto_groups": auto_groups,
        "hidden_clients": hidden_by_limit + hidden_by_port,
        "hidden_by_limit": hidden_by_limit,
        "hidden_by_port": hidden_by_port,
        "hidden_devices": hidden_devices,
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
        # A client labelled by its UniFi alias can still be found by the DHCP
        # hostname the operator may remember from the controller.
        for node in graph.nodes:
            if any(needle in str(name).lower() for name in node.meta.get("search_names") or []):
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

"""Extra diagram pages: VLANs, per-VLAN detail, Wi-Fi and the client inventory.

The topology page answers "what is cabled to what". These pages answer the
follow-up questions an engineer asks during a handover: which VLAN lives on
which switch port, what sits on one VLAN, which AP carries which SSID, and
where is every client.

Pages are ordinary :class:`Graph` objects, so they use the same layout helpers,
draw.io emitter, redaction and port-anchor logic as the main diagram. They are
only emitted into the ``.drawio`` document; the SVG preview stays a single
topology page.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable, Optional

from app import catalog, panels
from app.graph import (
    Filters,
    _device_node,
    canonical_mac,
    device_scope,
    edge_id,
    group_id,
    group_tags,
    slug,
)
from app.models import Client, Device, Edge, Graph, Network, Node, Snapshot, Wlan

MARGIN = 48.0
TITLE_HEIGHT = 34.0
TITLE_GAP = 26.0
COLUMN_GAP = 210.0
ROW_GAP = 26.0
CARD_WIDTH = 260.0
CARD_HEIGHT = 68.0
GRID_GAP = 16.0
MAX_GRID_WIDTH = 1800.0
MAX_INVENTORY = 1000
MAX_VLANS = 64
MAX_VLAN_PAGES = 12
MAX_VLAN_CLIENTS = 24
# Locations page geometry. Containers use absolute coordinates on the graph;
# the draw.io emitter converts children to parent-relative cells.
LOCATION_PAD = 18.0
LOCATION_HEADER = 36.0
LOCATION_GAP = 24.0
RACK_GAP = 18.0
CARD_GAP = 10.0


def build_pages(
    snapshot: Snapshot, filters: Optional[Filters] = None
) -> list[tuple[str, Graph]]:
    """Build the non-topology pages in display order."""
    filters = (filters or Filters()).normalised()
    devices, excluded = device_scope(snapshot, filters)
    pool = _client_pool(snapshot, filters)
    if excluded:
        pool = [
            client
            for client in pool
            if canonical_mac(
                client.switch_mac if client.wired else client.ap_mac
            )
            not in excluded
        ]

    pages: list[tuple[str, Graph]] = []
    vlan = _vlan_page(snapshot, filters, devices, pool)
    if vlan is not None:
        pages.append(("VLANs", vlan))
    pages.extend(_vlan_pages(snapshot, devices, pool))
    wifi = _wifi_page(snapshot, filters, devices, pool)
    if wifi is not None:
        pages.append(("Wi-Fi", wifi))
    locations = _locations_page(snapshot, devices)
    if locations is not None:
        pages.append(("Locations", locations))
    clients = _clients_page(snapshot, filters, devices, pool)
    if clients is not None:
        pages.append(("Clients", clients))
    return pages


def _client_pool(snapshot: Snapshot, filters: Filters) -> list[Client]:
    """Clients in scope, before the topology page's max-clients limit."""
    pool = [c for c in snapshot.clients if (not filters.hide_offline or c.online)]
    if filters.clients == "none":
        return []
    if filters.clients == "wired":
        pool = [c for c in pool if c.wired]
    if filters.vlan is not None:
        pool = [c for c in pool if c.vlan == filters.vlan]
    hidden = set(filters.hide_ports)
    if hidden:
        pool = [
            c
            for c in pool
            if not (
                c.wired
                and c.switch_mac
                and c.switch_port
                and f"{canonical_mac(c.switch_mac)}:{c.switch_port}" in hidden
            )
        ]
    pool.sort(key=lambda c: (not c.wired, (c.display_name or c.ip or c.mac).lower()))
    return pool


def _section(title: str, subtitle: str = "") -> Node:
    bits = [title]
    if subtitle:
        bits.append(subtitle)
    return Node(
        id="n:page:title",
        kind="section",
        label=" — ".join(bits),
        width=760.0,
        height=TITLE_HEIGHT,
        meta={},
    )


def _device_label(device: Device) -> str:
    return device.name or device.model_name or device.mac


def _node_device(device: Device, sublabel: str) -> Node:
    node = _device_node(device, ports_on_devices=False)
    node.sublabel = sublabel
    return node


def _vlan_page(
    snapshot: Snapshot,
    filters: Filters,
    devices: list[Device],
    pool: list[Client],
) -> Optional[Graph]:
    networks: dict[int, list[Network]] = defaultdict(list)
    for network in snapshot.networks:
        if network.vlan is not None:
            networks[network.vlan].append(network)

    # VLANs seen on ports, trunks, clients or WLAN configuration. A network row
    # without ports still deserves a card, so start from the controller list and
    # extend it with what the topology actually uses.
    seen: set[int] = set(networks)
    for device in devices:
        for port in device.ports:
            if port.vlan is not None:
                seen.add(port.vlan)
            seen.update(port.tagged_vlans)
            if port.network_id:
                network = snapshot.network_by_id(port.network_id)
                if network is not None and network.vlan is not None:
                    seen.add(network.vlan)
    for client in pool:
        if client.vlan is not None:
            seen.add(client.vlan)
    for wlan in snapshot.wlans:
        if wlan.vlan is not None:
            seen.add(wlan.vlan)
    if not seen:
        return None

    usage = _vlan_usage(snapshot, devices)

    vlans = sorted(seen)[:MAX_VLANS]
    client_counts = Counter(c.vlan for c in pool if c.vlan is not None)

    title = _section(
        f"VLANs and networks — {snapshot.site_name or snapshot.site}",
        f"{len(vlans)} VLAN{'s' if len(vlans) != 1 else ''} in scope"
        + (f" (showing the first {MAX_VLANS})" if len(seen) > MAX_VLANS else ""),
    )
    nodes: dict[str, Node] = {title.id: title}
    edges: list[Edge] = []
    left: list[Node] = []
    right: list[Node] = []
    vlan_nodes: dict[int, Node] = {}

    for vlan in vlans:
        nets = networks.get(vlan, [])
        names = [network.name for network in nets if network.name]
        subnets = [network.subnet for network in nets if network.subnet]
        bits: list[str] = []
        if names:
            bits.append(", ".join(names))
        if subnets:
            bits.append(", ".join(subnets))
        if client_counts.get(vlan):
            count = client_counts[vlan]
            bits.append(f"{count} client{'s' if count != 1 else ''}")
        label = f"VLAN {vlan}"
        node = Node(
            id=f"n:vlan:{vlan}",
            kind="vlan",
            label=label,
            sublabel=" · ".join(bits),
            width=230.0,
            height=56.0,
            meta={
                "vlan": vlan,
                "tooltip": _vlan_tooltip(vlan, nets, client_counts.get(vlan, 0)),
            },
        )
        vlan_nodes[vlan] = node
        left.append(node)
        nodes[node.id] = node

    for device in devices:
        mac = canonical_mac(device.mac)
        device_usage = usage.get(mac, {})
        if not device_usage:
            continue
        access_vlans = sorted(
            vlan for vlan, counts in device_usage.items() if counts["access"]
        )
        trunk_vlans = sorted(
            vlan for vlan, counts in device_usage.items() if counts["trunk"]
        )
        bits = [device.model_name or device.family or "device"]
        if access_vlans:
            shown = ", ".join(str(vlan) for vlan in access_vlans[:6])
            if len(access_vlans) > 6:
                shown += ", …"
            bits.append(f"access {shown}")
        if trunk_vlans:
            bits.append(
                f"{len(trunk_vlans)} trunk VLAN{'s' if len(trunk_vlans) != 1 else ''}"
            )
        node = _node_device(device, " · ".join(bits))
        right.append(node)
        nodes[node.id] = node

        for vlan in sorted(device_usage):
            vlan_node = vlan_nodes.get(vlan)
            if vlan_node is None:
                continue
            counts = device_usage[vlan]
            parts: list[str] = []
            if counts["access"]:
                parts.append(
                    f"{counts['access']} access"
                    + ("" if counts["access"] == 1 else " ports")
                )
            if counts["trunk"]:
                parts.append(
                    f"{counts['trunk']} trunk"
                    + ("" if counts['trunk'] == 1 else " ports")
                )
            edges.append(
                Edge(
                    id=edge_id("vlan", vlan, mac),
                    source=vlan_node.id,
                    target=node.id,
                    label=" · ".join(parts),
                    kind="vlan",
                    meta={"horizontal": True},
                )
            )

    graph = Graph(
        title="VLANs",
        nodes=list(nodes.values()),
        edges=edges,
        legend=False,
    )
    _column_layout(graph, title, left, right)
    graph.stats = {"page": "VLANs", "vlans": len(vlans), "devices": len(right)}
    return graph


def _vlan_tooltip(vlan: int, networks: Iterable[Network], clients: int) -> str:
    bits = [f"VLAN {vlan}"]
    for network in networks:
        detail = " · ".join(
            part
            for part in (
                network.name,
                network.purpose,
                network.subnet,
                "DHCP" if network.dhcp_enabled else "",
            )
            if part
        )
        if detail:
            bits.append(detail)
    if clients:
        bits.append(f"{clients} client{'s' if clients != 1 else ''} in scope")
    return " · ".join(bits)


def _vlan_usage(
    snapshot: Snapshot, devices: list[Device]
) -> dict[str, dict[int, dict[str, int]]]:
    """Per-device VLAN usage: access ports vs tagged/trunk ports."""
    usage: dict[str, dict[int, dict[str, int]]] = defaultdict(
        lambda: defaultdict(lambda: {"access": 0, "trunk": 0})
    )
    for device in devices:
        mac = canonical_mac(device.mac)
        for port in device.ports:
            candidates: set[int] = set()
            if port.vlan is not None:
                candidates.add(port.vlan)
            candidates.update(port.tagged_vlans)
            if port.network_id:
                network = snapshot.network_by_id(port.network_id)
                if network is not None and network.vlan is not None:
                    candidates.add(network.vlan)
            for vlan in candidates:
                if vlan in port.tagged_vlans:
                    usage[mac][vlan]["trunk"] += 1
                else:
                    usage[mac][vlan]["access"] += 1
    return usage


def _attachment_label(
    client: Client, device_names: dict[str, str], ap_names: dict[str, str]
) -> str:
    """Switch/port or AP/SSID/signal summary for a client card."""
    if client.wired:
        return " · ".join(
            part
            for part in (
                device_names.get(canonical_mac(client.switch_mac), ""),
                f"Port {client.switch_port}" if client.switch_port else "",
            )
            if part
        )
    return " · ".join(
        part
        for part in (
            ap_names.get(canonical_mac(client.ap_mac), ""),
            client.essid,
            f"{client.signal} dBm" if client.signal is not None else "",
        )
        if part
    )


def _vlan_pages(
    snapshot: Snapshot, devices: list[Device], pool: list[Client]
) -> list[tuple[str, Graph]]:
    """One page per busy VLAN, showing its devices, SSIDs and clients.

    The summary VLANs page answers "which VLAN is where". These pages answer
    "what is on VLAN 20" during a handover. Only the VLANs with at least one
    device, SSID or client are expanded, and the busiest are preferred so a
    site with dozens of VLANs does not turn into dozens of pages.
    """
    usage = _vlan_usage(snapshot, devices)
    networks: dict[int, list[Network]] = defaultdict(list)
    for network in snapshot.networks:
        if network.vlan is not None:
            networks[network.vlan].append(network)
    wlans: dict[int, list[Wlan]] = defaultdict(list)
    for wlan in snapshot.wlans:
        if wlan.vlan is not None:
            wlans[wlan.vlan].append(wlan)
    clients: dict[int, list[Client]] = defaultdict(list)
    for client in pool:
        if client.vlan is not None:
            clients[client.vlan].append(client)

    devices_by_vlan: dict[int, list[tuple[Device, dict[str, int]]]] = defaultdict(list)
    for device in devices:
        for vlan, counts in usage.get(canonical_mac(device.mac), {}).items():
            devices_by_vlan[vlan].append((device, counts))

    candidates: list[tuple[int, int]] = []
    for vlan in set(networks) | set(wlans) | set(clients):
        score = (
            len(clients.get(vlan, ())) * 2
            + len(devices_by_vlan.get(vlan, ()))
            + len(wlans.get(vlan, ()))
        )
        if score:
            candidates.append((score, vlan))
    chosen = sorted(
        sorted(candidates, key=lambda item: (-item[0], item[1]))[:MAX_VLAN_PAGES],
        key=lambda item: item[1],
    )

    device_names = {
        canonical_mac(device.mac): _device_label(device) for device in devices
    }
    ap_names = {
        canonical_mac(device.mac): _device_label(device)
        for device in devices
        if (device.family or catalog.family_for(device.model, device.type)) == "ap"
    }

    built: list[tuple[str, Graph]] = []
    for _score, vlan in chosen:
        nets = networks.get(vlan, [])
        names = [network.name for network in nets if network.name]
        subnets = [network.subnet for network in nets if network.subnet]
        clients_here = clients.get(vlan, [])
        devices_here = sorted(
            devices_by_vlan.get(vlan, ()),
            key=lambda item: (_device_label(item[0]).lower(), item[0].mac),
        )
        wlans_here = sorted(
            wlans.get(vlan, ()), key=lambda wlan: (wlan.name or "").lower()
        )

        title = _section(
            f"VLAN {vlan} — {snapshot.site_name or snapshot.site}",
            " · ".join(
                part
                for part in (
                    ", ".join(names),
                    ", ".join(subnets),
                    f"{len(clients_here)} client{'s' if len(clients_here) != 1 else ''}",
                    f"{len(devices_here)} device{'s' if len(devices_here) != 1 else ''}",
                    f"{len(wlans_here)} SSID{'s' if len(wlans_here) != 1 else ''}",
                )
                if part
            ),
        )
        nodes: dict[str, Node] = {title.id: title}
        edges: list[Edge] = []

        vlan_bits = [", ".join(names), ", ".join(subnets)]
        if clients_here:
            vlan_bits.append(
                f"{len(clients_here)} client{'s' if len(clients_here) != 1 else ''}"
            )
        vlan_node = Node(
            id=f"n:vlan:{vlan}",
            kind="vlan",
            label=f"VLAN {vlan}",
            sublabel=" · ".join(part for part in vlan_bits if part),
            width=230.0,
            height=56.0,
            meta={
                "vlan": vlan,
                "tooltip": _vlan_tooltip(vlan, nets, len(clients_here)),
            },
        )
        nodes[vlan_node.id] = vlan_node
        right: list[Node] = []

        for device, counts in devices_here:
            parts = []
            if counts["access"]:
                parts.append(f"{counts['access']} access")
            if counts["trunk"]:
                parts.append(f"{counts['trunk']} trunk")
            node = _node_device(device, " · ".join(parts) or "device")
            right.append(node)
            nodes[node.id] = node
            edges.append(
                Edge(
                    id=edge_id("vlanpage-device", vlan, device.mac),
                    source=vlan_node.id,
                    target=node.id,
                    label=" · ".join(parts),
                    kind="vlan",
                    meta={"horizontal": True},
                )
            )

        for wlan in wlans_here:
            bits = [
                part
                for part in (
                    wlan.security,
                    wlan.band,
                    "guest" if wlan.guest else "",
                    "" if wlan.enabled else "disabled",
                )
                if part
            ]
            node = Node(
                id=f"n:wlan:{slug(wlan.name or 'unknown')}",
                kind="wlan",
                label=wlan.name or "Unknown SSID",
                sublabel=" · ".join(bits),
                width=230.0,
                height=54.0,
                meta={
                    "ssid": wlan.name,
                    "tooltip": " · ".join([wlan.name or "Unknown SSID", *bits]),
                },
            )
            right.append(node)
            nodes[node.id] = node
            edges.append(
                Edge(
                    id=edge_id("vlanpage-ssid", vlan, wlan.name),
                    source=vlan_node.id,
                    target=node.id,
                    label="SSID",
                    kind="wireless",
                    meta={"horizontal": True},
                )
            )

        labels = _unique_labels(clients_here)
        shown = clients_here[:MAX_VLAN_CLIENTS]
        for client in shown:
            bits = [
                part
                for part in (
                    client.ip,
                    _attachment_label(client, device_names, ap_names),
                    "" if client.online else "offline",
                )
                if part
            ]
            node = Node(
                id=f"n:inv:{slug(canonical_mac(client.mac))}",
                kind="inventory",
                label=labels.get(client.mac, client.display_name or client.mac),
                sublabel=" · ".join(bits),
                width=CARD_WIDTH,
                height=CARD_HEIGHT,
                mac=client.mac.lower(),
                meta={
                    "family": "client",
                    "wired": client.wired,
                    "essid": client.essid,
                    "signal": client.signal,
                    "vlan": vlan,
                    "online": client.online,
                    "tooltip": " · ".join(
                        part
                        for part in (
                            f"MAC {client.mac}",
                            f"IP {client.ip}" if client.ip else "",
                            "wired" if client.wired else "wireless",
                            _attachment_label(client, device_names, ap_names),
                            "" if client.online else "offline",
                        )
                        if part
                    ),
                },
            )
            right.append(node)
            nodes[node.id] = node
            edges.append(
                Edge(
                    id=edge_id("vlanpage-client", vlan, client.mac),
                    source=vlan_node.id,
                    target=node.id,
                    kind="client",
                    meta={"horizontal": True},
                )
            )

        remaining = len(clients_here) - len(shown)
        if remaining:
            node = Node(
                id="n:inv:more",
                kind="inventory",
                label=f"{remaining} more client{'s' if remaining != 1 else ''}",
                sublabel="See the Clients page",
                width=CARD_WIDTH,
                height=CARD_HEIGHT,
                meta={"aggregate": True, "count": remaining},
            )
            right.append(node)
            nodes[node.id] = node
            edges.append(
                Edge(
                    id=edge_id("vlanpage-more", vlan),
                    source=vlan_node.id,
                    target=node.id,
                    kind="client",
                    meta={"horizontal": True},
                )
            )

        graph = Graph(
            title=f"VLAN {vlan}",
            nodes=list(nodes.values()),
            edges=edges,
            legend=False,
        )
        _column_layout(graph, title, [vlan_node], right)
        graph.stats = {
            "page": f"VLAN {vlan}",
            "vlan": vlan,
            "devices": len(devices_here),
            "ssids": len(wlans_here),
            "clients": len(clients_here),
            "shown": len(shown),
        }
        built.append((f"VLAN {vlan}", graph))
    return built


def _wifi_page(
    snapshot: Snapshot,
    filters: Filters,
    devices: list[Device],
    pool: list[Client],
) -> Optional[Graph]:
    configured: dict[str, Wlan] = {}
    for wlan in snapshot.wlans:
        configured[(wlan.name or "").strip().lower()] = wlan

    wireless = [client for client in pool if not client.wired]
    observed_counts = Counter(
        (client.essid or "").strip().lower() for client in wireless if client.essid
    )
    names = sorted(
        {name for name in configured if name} | {name for name in observed_counts if name}
    )
    if not names and not wireless:
        return None

    aps = [
        device
        for device in devices
        if (device.family or catalog.family_for(device.model, device.type)) == "ap"
    ]
    ap_nodes: dict[str, Node] = {
        canonical_mac(device.mac): _node_device(device, "") for device in aps
    }
    ap_clients = Counter(canonical_mac(c.ap_mac) for c in wireless if c.ap_mac)
    for mac, node in ap_nodes.items():
        count = ap_clients.get(mac, 0)
        node.sublabel = " · ".join(
            part
            for part in (
                node.meta.get("model_name") or node.meta.get("model") or "access point",
                f"{count} client{'s' if count != 1 else ''}" if count else "",
            )
            if part
        )

    title = _section(
        f"Wi-Fi — {snapshot.site_name or snapshot.site}",
        f"{len(names)} SSID{'s' if len(names) != 1 else ''} · "
        f"{len(aps)} access point{'s' if len(aps) != 1 else ''} · "
        f"{len(wireless)} wireless client{'s' if len(wireless) != 1 else ''}",
    )
    nodes: dict[str, Node] = {title.id: title}
    edges: list[Edge] = []
    left: list[Node] = []

    usage: Counter[tuple[str, str]] = Counter(
        ((c.essid or "").strip().lower(), canonical_mac(c.ap_mac))
        for c in wireless
        if c.essid and c.ap_mac
    )
    for name in names:
        wlan = configured.get(name)
        count = observed_counts.get(name, 0)
        bits: list[str] = []
        if wlan is not None:
            if wlan.security:
                bits.append(wlan.security)
            if wlan.band:
                bits.append(wlan.band)
            if wlan.vlan is not None:
                bits.append(f"VLAN {wlan.vlan}")
            if wlan.guest:
                bits.append("guest")
            if not wlan.enabled:
                bits.append("disabled")
        if count:
            bits.append(f"{count} client{'s' if count != 1 else ''}")
        label = (wlan.name if wlan is not None and wlan.name else name) or "Unknown SSID"
        node = Node(
            id=f"n:wlan:{slug(name or label)}",
            kind="wlan",
            label=label,
            sublabel=" · ".join(bits),
            width=230.0,
            height=54.0,
            meta={"ssid": label, "tooltip": " · ".join([label, *bits])},
        )
        left.append(node)
        nodes[node.id] = node

    right: list[Node] = list(ap_nodes.values())
    for node in right:
        nodes[node.id] = node

    for (ssid, ap_mac), count in sorted(usage.items()):
        ssid_node = nodes.get(f"n:wlan:{slug(ssid)}")
        ap_node = ap_nodes.get(ap_mac)
        if ssid_node is None or ap_node is None:
            continue
        edges.append(
            Edge(
                id=edge_id("wifi", ssid, ap_mac),
                source=ssid_node.id,
                target=ap_node.id,
                label=f"{count} client{'s' if count != 1 else ''}",
                kind="wireless",
                meta={"horizontal": True},
            )
        )

    graph = Graph(
        title="Wi-Fi",
        nodes=list(nodes.values()),
        edges=edges,
        legend=False,
    )
    _column_layout(graph, title, left, right)
    graph.stats = {
        "page": "Wi-Fi",
        "ssids": len(left),
        "access_points": len(right),
        "wireless_clients": len(wireless),
    }
    return graph


def _locations_page(snapshot: Snapshot, devices: list[Device]) -> Optional[Graph]:
    """Devices grouped into nested building and rack containers.

    UniFi does not expose floor or rack metadata, so this page uses the same
    explicit convention as the rest of UniMapper: tag a device ``building:HQ``
    or ``rack:R12`` and it appears inside that group. Buildings hold racks,
    racks hold device cards, and devices without a rack sit directly in their
    building. A rack without a building tag becomes a standalone container.
    """
    building_names: dict[str, str] = {}
    unracked: dict[str, list[Device]] = defaultdict(list)
    building_racks: dict[str, dict[str, list[Device]]] = defaultdict(
        lambda: defaultdict(list)
    )
    standalone_racks: dict[str, list[Device]] = defaultdict(list)

    for device in devices:
        tags = group_tags(device.tags)
        building = next((name for kind, name in tags if kind == "building"), "")
        rack = next((name for kind, name in tags if kind == "rack"), "")
        if building:
            building_names[group_id("building", building)] = building
            if rack:
                building_racks[building][rack].append(device)
            else:
                unracked[building].append(device)
        elif rack:
            standalone_racks[rack].append(device)

    if not building_names and not standalone_racks:
        return None

    def members(items: list[Device]) -> list[Device]:
        unique = {canonical_mac(device.mac): device for device in items}
        return sorted(
            unique.values(),
            key=lambda device: (device.name or device.mac).lower(),
        )

    def card(device: Device) -> Node:
        sublabel = " · ".join(
            part
            for part in (
                device.ip,
                device.model_name or device.family or "device",
            )
            if part
        )
        return _node_device(device, sublabel)

    def make_rack(
        name: str,
        items: list[Device],
        building: str,
        building_gid: str,
    ) -> tuple[Node, list[Node]]:
        cards = [card(device) for device in members(items)]
        width = max([LOCATION_PAD * 2 + 200.0] + [item.width + 2 * LOCATION_PAD for item in cards])
        content = sum(item.height for item in cards) + CARD_GAP * max(0, len(cards) - 1)
        height = LOCATION_HEADER + content + LOCATION_PAD
        ports = sum(len(device.ports) for device in members(items))
        bits = [f"{len(cards)} device{'s' if len(cards) != 1 else ''}"]
        if building:
            bits.append(f"in {building}")
        bits.append(f"{ports} port{'s' if ports != 1 else ''}")
        rack_id = (
            f"{building_gid}:rack:{slug(name)}"
            if building_gid
            else group_id("rack", name)
        )
        node = Node(
            id=rack_id,
            kind="rack",
            label=f"Rack · {name}",
            sublabel=" · ".join(bits),
            width=width,
            height=height,
            meta={
                "container": True,
                "group_kind": "rack",
                "group_name": name,
                "tooltip": " · ".join(
                    [
                        f"Rack {name}",
                        f"in {building}" if building else "no building tag",
                        f"{len(cards)} device{'s' if len(cards) != 1 else ''}",
                        f"{ports} port{'s' if ports != 1 else ''}",
                        ", ".join(device.name or device.mac for device in members(items)[:8]),
                    ]
                ),
            },
        )
        for item in cards:
            item.parent = node.id
        return node, cards

    building_count = len(building_names)
    rack_count = sum(len(racks) for racks in building_racks.values()) + len(
        standalone_racks
    )
    title = _section(
        f"Buildings and racks — {snapshot.site_name or snapshot.site}",
        f"{building_count} building{'s' if building_count != 1 else ''} · "
        f"{rack_count} rack{'s' if rack_count != 1 else ''} · "
        f"{len(devices)} device{'s' if len(devices) != 1 else ''} in scope",
    )

    ordered: list[Node] = [title]
    y = MARGIN + TITLE_HEIGHT + TITLE_GAP
    width = title.width + 2 * MARGIN
    building_blocks: list[tuple[Node, list[tuple[Node, list[Node]]], list[Node]]] = []

    for building_gid, building in sorted(
        building_names.items(), key=lambda item: item[1].lower()
    ):
        racks: list[tuple[Node, list[Node]]] = []
        rack_members: list[Device] = []
        for rack_name, items in sorted(
            building_racks.get(building, {}).items(), key=lambda item: item[0].lower()
        ):
            rack, cards = make_rack(rack_name, items, building, building_gid)
            racks.append((rack, cards))
            rack_members.extend(items)

        loose = [card(device) for device in members(unracked.get(building, []))]
        all_devices = members([*rack_members, *unracked.get(building, [])])
        ports = sum(len(device.ports) for device in all_devices)
        rack_row_width = (
            sum(rack.width for rack, _cards in racks)
            + RACK_GAP * max(0, len(racks) - 1)
        )
        rack_row_height = max((rack.height for rack, _cards in racks), default=0.0)
        loose_width = max((item.width for item in loose), default=0.0)
        loose_height = sum(item.height for item in loose) + CARD_GAP * max(
            0, len(loose) - 1
        )
        block_width = max(rack_row_width, loose_width, 260.0) + 2 * LOCATION_PAD
        block_height = (
            LOCATION_HEADER
            + rack_row_height
            + (CARD_GAP if racks and loose else 0.0)
            + loose_height
            + LOCATION_PAD
        )
        bits = [f"{len(all_devices)} device{'s' if len(all_devices) != 1 else ''}"]
        if racks:
            bits.append(f"{len(racks)} rack{'s' if len(racks) != 1 else ''}")
        bits.append(f"{ports} port{'s' if ports != 1 else ''}")
        building_node = Node(
            id=building_gid,
            kind="building",
            label=f"Building · {building}",
            sublabel=" · ".join(bits),
            width=block_width,
            height=block_height,
            meta={
                "container": True,
                "group_kind": "building",
                "group_name": building,
                "tooltip": " · ".join(
                    [
                        f"Building {building}",
                        f"{len(racks)} rack{'s' if len(racks) != 1 else ''}",
                        f"{len(all_devices)} device{'s' if len(all_devices) != 1 else ''}",
                        f"{ports} port{'s' if ports != 1 else ''}",
                        ", ".join(device.name or device.mac for device in all_devices[:8]),
                    ]
                ),
            },
        )
        for rack, _cards in racks:
            rack.parent = building_node.id
        for item in loose:
            item.parent = building_node.id
        building_blocks.append((building_node, racks, loose))

    for building_node, racks, loose in building_blocks:
        building_node.x = MARGIN
        building_node.y = y
        rack_x = building_node.x + LOCATION_PAD
        rack_y = building_node.y + LOCATION_HEADER
        for rack, cards in racks:
            rack.x = rack_x
            rack.y = rack_y
            card_y = rack.y + LOCATION_HEADER
            for item in cards:
                item.x = rack.x + LOCATION_PAD
                item.y = card_y
                card_y += item.height + CARD_GAP
            rack_x += rack.width + RACK_GAP
        loose_y = rack_y + max((rack.height for rack, _cards in racks), default=0.0)
        if racks and loose:
            loose_y += CARD_GAP
        for item in loose:
            item.x = building_node.x + LOCATION_PAD
            item.y = loose_y
            loose_y += item.height + CARD_GAP
        width = max(width, building_node.right + MARGIN)
        y += building_node.height + LOCATION_GAP
        ordered.append(building_node)
        for rack, cards in racks:
            ordered.append(rack)
            ordered.extend(cards)
        ordered.extend(loose)

    for rack_name, items in sorted(
        standalone_racks.items(), key=lambda item: item[0].lower()
    ):
        rack, cards = make_rack(rack_name, items, "", "")
        rack.x = MARGIN
        rack.y = y
        card_y = rack.y + LOCATION_HEADER
        for item in cards:
            item.x = rack.x + LOCATION_PAD
            item.y = card_y
            card_y += item.height + CARD_GAP
        width = max(width, rack.right + MARGIN)
        y += rack.height + LOCATION_GAP
        ordered.append(rack)
        ordered.extend(cards)

    graph = Graph(
        title="Locations",
        nodes=ordered,
        edges=[],
        legend=False,
    )
    graph.width = width
    graph.height = max(y - LOCATION_GAP + MARGIN, MARGIN + TITLE_HEIGHT)
    graph.stats = {
        "page": "Locations",
        "groups": building_count + rack_count,
        "buildings": building_count,
        "racks": rack_count,
        "devices": sum(
            len(members(items))
            for racks in building_racks.values()
            for items in racks.values()
        )
        + sum(len(members(items)) for items in standalone_racks.values())
        + sum(len(members(items)) for items in unracked.values()),
    }
    return graph


def _unique_labels(clients: list[Client]) -> dict[str, str]:
    """Human labels keyed by MAC, disambiguating reused names."""
    groups: dict[str, list[Client]] = defaultdict(list)
    for client in clients:
        name = client.display_name
        if name:
            groups[name.lower()].append(client)
    labels: dict[str, str] = {}
    for client in clients:
        name = client.display_name
        if not name:
            labels[client.mac] = client.ip or client.mac
            continue
        if len(groups[name.lower()]) == 1:
            labels[client.mac] = name
            continue
        if client.ip:
            suffix = client.ip.rsplit(".", 1)[-1]
        else:
            suffix = canonical_mac(client.mac)[-5:]
        labels[client.mac] = f"{name} ({suffix})"
    return labels


def _clients_page(
    snapshot: Snapshot,
    filters: Filters,
    devices: list[Device],
    pool: list[Client],
) -> Optional[Graph]:
    if not pool:
        return None
    total = len(pool)
    shown = pool[:MAX_INVENTORY]
    labels = _unique_labels(pool)
    device_names = {
        canonical_mac(device.mac): _device_label(device) for device in devices
    }
    ap_names = {
        canonical_mac(device.mac): _device_label(device)
        for device in devices
        if (device.family or catalog.family_for(device.model, device.type)) == "ap"
    }

    title = _section(
        f"Clients — {snapshot.site_name or snapshot.site}",
        f"{total} client{'s' if total != 1 else ''} in scope · "
        f"{sum(1 for c in pool if c.wired)} wired · "
        f"{sum(1 for c in pool if not c.wired)} wireless"
        + (f" · showing the first {MAX_INVENTORY}" if total > MAX_INVENTORY else ""),
    )
    nodes: dict[str, Node] = {title.id: title}
    cards: list[Node] = []

    for client in shown:
        mac = canonical_mac(client.mac)
        bits: list[str] = []
        if client.ip:
            bits.append(client.ip)
        if client.vlan is not None:
            bits.append(f"VLAN {client.vlan}")
        if client.wired:
            name = device_names.get(canonical_mac(client.switch_mac), "")
            attachment = " · ".join(
                part
                for part in (
                    name,
                    f"Port {client.switch_port}" if client.switch_port else "",
                )
                if part
            )
            if attachment:
                bits.append(attachment)
        else:
            name = ap_names.get(canonical_mac(client.ap_mac), "")
            attachment = " · ".join(
                part
                for part in (
                    name,
                    client.essid,
                    f"{client.signal} dBm" if client.signal is not None else "",
                )
                if part
            )
            if attachment:
                bits.append(attachment)
        if not client.online:
            bits.append("offline")
        tooltip_parts = [
            f"MAC {client.mac}",
            f"IP {client.ip}" if client.ip else "",
            f"VLAN {client.vlan}" if client.vlan is not None else "",
            "wired" if client.wired else "wireless",
            f"switch {device_names.get(canonical_mac(client.switch_mac), '')} port {client.switch_port}"
            if client.wired and client.switch_mac
            else "",
            f"AP {ap_names.get(canonical_mac(client.ap_mac), '')} SSID {client.essid} signal {client.signal} dBm"
            if not client.wired and client.ap_mac
            else "",
            "offline" if not client.online else "online",
        ]
        card = Node(
            id=f"n:inv:{slug(mac)}",
            kind="inventory",
            label=labels.get(client.mac, client.display_name or client.mac),
            sublabel=" · ".join(bits),
            width=CARD_WIDTH,
            height=CARD_HEIGHT,
            mac=client.mac.lower(),
            meta={
                "family": "client",
                "wired": client.wired,
                "essid": client.essid,
                "signal": client.signal,
                "vlan": client.vlan,
                "online": client.online,
                "tooltip": " · ".join(part for part in tooltip_parts if part),
            },
        )
        cards.append(card)
        nodes[card.id] = card

    graph = Graph(
        title="Clients",
        nodes=list(nodes.values()),
        edges=[],
        legend=False,
    )
    _grid_layout(graph, title, cards)
    graph.stats = {
        "page": "Clients",
        "clients": total,
        "shown": len(cards),
        "wired": sum(1 for c in shown if c.wired),
        "wireless": sum(1 for c in shown if not c.wired),
    }
    return graph


def _column_layout(
    graph: Graph, title: Node, left: list[Node], right: list[Node]
) -> None:
    title.x = MARGIN
    title.y = MARGIN
    start = MARGIN + TITLE_HEIGHT + TITLE_GAP
    left_width = max((node.width for node in left), default=0.0)
    right_x = MARGIN + left_width + COLUMN_GAP if left and right else MARGIN

    y = start
    for node in left:
        node.x = MARGIN
        node.y = y
        y += node.height + ROW_GAP
    left_bottom = y

    y = start
    for node in right:
        node.x = right_x
        node.y = y
        y += node.height + ROW_GAP
    right_bottom = y

    width = max(
        [title.x + title.width, MARGIN + left_width]
        + ([right_x + max(node.width for node in right)] if right else [])
    )
    height = max(left_bottom, right_bottom, title.y + title.height)
    graph.width = width + MARGIN
    graph.height = height + MARGIN


def _grid_layout(graph: Graph, title: Node, cards: list[Node]) -> None:
    title.x = MARGIN
    title.y = MARGIN
    start = MARGIN + TITLE_HEIGHT + TITLE_GAP
    available = max(CARD_WIDTH, MAX_GRID_WIDTH - 2 * MARGIN)
    columns = max(1, int((available + GRID_GAP) // (CARD_WIDTH + GRID_GAP)))
    for index, card in enumerate(cards):
        row, column = divmod(index, columns)
        card.x = MARGIN + column * (CARD_WIDTH + GRID_GAP)
        card.y = start + row * (CARD_HEIGHT + GRID_GAP)
    rows = (len(cards) + columns - 1) // columns if cards else 0
    width = MARGIN + columns * CARD_WIDTH + max(0, columns - 1) * GRID_GAP
    height = start + rows * CARD_HEIGHT + max(0, rows - 1) * GRID_GAP
    graph.width = max(width, title.x + title.width) + MARGIN
    graph.height = height + MARGIN

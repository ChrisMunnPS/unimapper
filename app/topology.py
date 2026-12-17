"""Inventory used by the per-device/port filter picker.

The diagram itself only needs aggregated counts, but the UI needs to know
which switch ports currently carry clients so it can offer *show*, *collapse*
and *hide* per port. This module keeps that shaping testable and separate from
the graph builder.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Optional

from app import catalog
from app.graph import canonical_mac
from app.models import Client, Snapshot


def filter_options(
    snapshot: Snapshot,
    vlan: Optional[int] = None,
    hide_offline: bool = True,
) -> dict:
    wired = [
        client
        for client in snapshot.clients
        if client.wired and client.switch_mac and client.switch_port
    ]
    if hide_offline:
        wired = [client for client in wired if client.online]
    if vlan is not None:
        wired = [client for client in wired if client.vlan == vlan]

    by_port: dict[tuple[str, int], list[Client]] = defaultdict(list)
    for client in wired:
        by_port[(canonical_mac(client.switch_mac), int(client.switch_port))].append(client)

    wireless: dict[str, list[Client]] = defaultdict(list)
    for client in snapshot.clients:
        if not client.wired and client.ap_mac:
            if hide_offline and not client.online:
                continue
            if vlan is not None and client.vlan != vlan:
                continue
            wireless[canonical_mac(client.ap_mac)].append(client)

    devices = []
    for device in sorted(
        snapshot.devices,
        key=lambda item: (catalog.family_rank(item.family), (item.name or item.mac).lower()),
    ):
        mac = canonical_mac(device.mac)
        ports = []
        for port in sorted(device.ports, key=lambda item: item.idx):
            members = by_port.get((mac, int(port.idx)), [])
            ports.append(
                {
                    "idx": port.idx,
                    "name": port.name or f"Port {port.idx}",
                    "up": bool(port.up),
                    "speed": int(port.speed or 0),
                    "media": port.media,
                    "poe": bool(port.poe),
                    "vlan": port.vlan,
                    "profile": port.profile,
                    "tagged_vlans": list(port.tagged_vlans),
                    "disabled": bool(port.disabled),
                    "stp_state": port.stp_state,
                    "lag": port.lag,
                    "clients": len(members),
                    "samples": [
                        member.display_name or member.ip or member.mac for member in members[:3]
                    ],
                }
            )
        ap_clients = wireless.get(mac, [])
        devices.append(
            {
                "mac": mac,
                "name": device.name or device.model_name or device.mac,
                "model": device.model,
                "model_name": device.model_name,
                "family": device.family or catalog.family_for(device.model, device.type),
                "ip": device.ip,
                "online": device.online,
                "parent": (
                    canonical_mac(device.uplink.parent_mac)
                    if device.uplink and device.uplink.parent_mac
                    else ""
                ),
                "ports": ports,
                "clients": sum(port["clients"] for port in ports),
                "wireless_clients": len(ap_clients),
            }
        )

    return {
        "site": snapshot.site_name or snapshot.site,
        "devices": devices,
        "vlans": sorted(
            {client.vlan for client in snapshot.clients if client.vlan is not None}
        ),
        "generated_at": snapshot.generated_at.isoformat(),
    }

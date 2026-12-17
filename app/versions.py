"""Diagram history helpers: stable topology fingerprints and filter scopes."""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from typing import Optional

from app.graph import Filters
from app.models import Snapshot


class InvalidDiagram(ValueError):
    pass


def snapshot_revision(snapshot: Snapshot) -> str:
    """A deterministic fingerprint of the topology, excluding scan timestamps.

    A saved diagram carries the revision it was exported from, so the UI can
    say whether the controller's topology has changed since that save.
    """
    devices = []
    for device in sorted(snapshot.devices, key=lambda item: (item.mac or "").lower()):
        devices.append(
            {
                "mac": (device.mac or "").lower(),
                "name": device.name,
                "model": device.model,
                "type": device.type,
                "family": device.family,
                "state": device.state,
                "adopted": device.adopted,
                "ip": device.ip,
                "version": device.version,
                "ports": [
                    [
                        port.idx,
                        port.name,
                        port.up,
                        port.speed,
                        port.media,
                        port.poe,
                        round(float(port.poe_power), 3),
                        port.network_id,
                        port.vlan,
                        port.profile,
                        list(port.tagged_vlans),
                        port.disabled,
                        port.stp_state,
                        port.lag,
                    ]
                    for port in sorted(device.ports, key=lambda item: item.idx)
                ],
                "uplink": None
                if device.uplink is None
                else [
                    (device.uplink.parent_mac or "").lower(),
                    device.uplink.port_idx,
                    device.uplink.remote_port,
                    device.uplink.type,
                    device.uplink.speed,
                    device.uplink.lag,
                ],
                "lldp": [
                    [(neighbor.mac or "").lower(), neighbor.name, neighbor.port, neighbor.local_port]
                    for neighbor in sorted(device.lldp, key=lambda item: (item.mac or "").lower())
                ],
            }
        )
    clients = []
    for client in sorted(snapshot.clients, key=lambda item: (item.mac or "").lower()):
        clients.append(
            [
                (client.mac or "").lower(),
                client.display_name,
                client.ip,
                client.wired,
                (client.switch_mac or "").lower(),
                client.switch_port,
                (client.ap_mac or "").lower(),
                client.essid,
                client.vlan,
                client.online,
            ]
        )
    networks = [
        [network.id, network.name, network.vlan, network.purpose, network.subnet]
        for network in sorted(snapshot.networks, key=lambda item: item.id)
    ]
    payload = {
        "site": snapshot.site,
        "devices": devices,
        "clients": clients,
        "networks": networks,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def scope_key(filters: Filters) -> str:
    payload = {
        "clients": filters.clients,
        "hide_offline": bool(filters.hide_offline),
        "unmanaged": bool(filters.unmanaged),
        "max_clients": int(filters.max_clients),
        "vlan": filters.vlan,
        "labels": filters.labels,
        "focus": (filters.focus or "").strip().lower(),
        "ports_on_devices": bool(filters.ports_on_devices),
    }
    # Only include the newer selectors when used, so scopes saved before they
    # existed keep matching their own filter combinations.
    if filters.exclude_devices:
        payload["exclude_devices"] = sorted(filters.exclude_devices)
    if filters.hide_ports:
        payload["hide_ports"] = sorted(filters.hide_ports)
    if filters.collapse_ports:
        payload["collapse_ports"] = sorted(filters.collapse_ports)
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def scope_label(filters: Filters) -> str:
    clients = {
        "all": "All clients",
        "wired": "Wired clients",
        "none": "Devices only",
    }.get(filters.clients, "Clients")
    labels = {
        "ports": "port labels",
        "speeds": "speed labels",
        "none": "no edge labels",
    }.get(filters.labels, "labels")
    if filters.labels == "ports" and filters.ports_on_devices:
        labels = "speed + PoE labels"
    parts = [clients]
    if filters.clients != "none" and filters.max_clients:
        parts.append(f"max {filters.max_clients}")
    parts.append(labels)
    if filters.ports_on_devices:
        parts.append("ports on cards")
    if filters.hide_offline:
        parts.append("online only")
    else:
        parts.append("incl. offline")
    if filters.unmanaged:
        parts.append("incl. unmanaged")
    if filters.vlan is not None:
        parts.append(f"VLAN {filters.vlan}")
    focus = (filters.focus or "").strip()
    if focus:
        parts.append(f"focus: {focus}")
    if filters.exclude_devices:
        parts.append(f"{len(filters.exclude_devices)} device(s) hidden")
    if filters.hide_ports:
        parts.append(f"clients hidden on {len(filters.hide_ports)} port(s)")
    if filters.collapse_ports:
        parts.append(f"clients collapsed on {len(filters.collapse_ports)} port(s)")
    return " · ".join(parts)


def validate_drawio_xml(xml: str, max_bytes: int) -> None:
    if not xml or not xml.strip():
        raise InvalidDiagram("The diagram is empty.")
    encoded = xml.encode("utf-8")
    if len(encoded) > max_bytes:
        raise InvalidDiagram(f"The diagram is larger than {max_bytes // (1024 * 1024)} MB.")
    upper = xml.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise InvalidDiagram("DTD and entity declarations are not allowed.")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise InvalidDiagram("The uploaded file is not valid draw.io XML.") from exc
    if root.tag not in ("mxfile", "mxGraphModel"):
        raise InvalidDiagram("Expected an mxfile or mxGraphModel draw.io document.")


def annotate(
    rows: list[dict],
    current_scope: str,
    current_revision: Optional[str],
) -> list[dict]:
    """Mark the newest version per scope and whether each save is stale.

    `rows` must already be sorted newest first.
    """
    seen_scopes: set[str] = set()
    items: list[dict] = []
    for index, row in enumerate(rows):
        item = dict(row)
        item["is_latest"] = item["scope"] not in seen_scopes
        item["latest_overall"] = index == 0
        item["is_current_scope"] = item["scope"] == current_scope
        item["outdated"] = (
            None if current_revision is None else item["revision"] != current_revision
        )
        seen_scopes.add(item["scope"])
        items.append(item)
    return items


def version_name(name: str) -> str:
    cleaned = "".join(ch for ch in (name or "") if ch.isprintable()).strip()
    return cleaned[:120]


def download_name(name: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in (name or "topology")).strip("-")
    return f"{safe or 'topology'}.drawio"


def iso_from_epoch(value: Optional[float]) -> Optional[str]:
    if value is None:
        return None
    from datetime import datetime, timezone

    return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()

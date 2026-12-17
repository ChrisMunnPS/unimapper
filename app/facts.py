"""Compact snapshot facts and topology drift ("what changed") helpers.

A saved diagram stores a small JSON fact sheet alongside the draw.io XML. The
fact sheet is deliberately shallow: enough to explain what changed between two
saves without keeping another full inventory in the database.

The same helpers power the *Compare* view and the read-only share page, which
is why everything here is plain, JSON-serialisable data.
"""

from __future__ import annotations

from typing import Any, Optional

from app.models import Snapshot


def snapshot_facts(snapshot: Snapshot) -> dict[str, Any]:
    """A stable, JSON-safe summary of one snapshot."""
    devices: dict[str, dict[str, Any]] = {}
    for device in snapshot.devices:
        mac = (device.mac or "").lower()
        devices[mac] = {
            "name": device.name or device.mac or "Device",
            "model": device.model or device.model_name or device.type or "",
            "family": device.family or device.type or "other",
            "online": bool(device.online),
            "state": int(device.state or 0),
            "ip": device.ip or "",
            "firmware": device.version or "",
            "ports": len(device.ports or []),
            "poe_used": round(float(device.poe_used or 0.0), 1),
        }

    clients: dict[str, dict[str, Any]] = {}
    for client in snapshot.clients:
        mac = (client.mac or "").lower()
        clients[mac] = {
            "hostname": client.display_name or client.ip or "Client",
            "wired": bool(client.wired),
            "online": bool(client.online),
            "vlan": client.vlan,
            "essid": client.essid or "",
            "ip": client.ip or "",
        }

    networks = {
        network.id: {
            "name": network.name,
            "vlan": network.vlan,
            "subnet": network.subnet or "",
            "enabled": bool(network.enabled),
        }
        for network in snapshot.networks
    }
    wlans = {
        wlan.id: {
            "name": wlan.name,
            "enabled": bool(wlan.enabled),
            "security": wlan.security or "",
            "vlan": wlan.vlan,
        }
        for wlan in snapshot.wlans
    }
    health = {item.name or "health": item.status or "" for item in snapshot.health}

    return {
        "site": snapshot.site,
        "site_name": snapshot.site_name,
        "devices": devices,
        "clients": clients,
        "networks": networks,
        "wlans": wlans,
        "health": health,
        "counts": {
            "devices": len(devices),
            "devices_online": sum(1 for item in devices.values() if item["online"]),
            "clients": len(clients),
            "clients_wired": sum(1 for item in clients.values() if item["wired"]),
            "networks": len(networks),
            "wlans": len(wlans),
        },
    }


def is_available(facts: Optional[dict[str, Any]]) -> bool:
    return bool(facts and isinstance(facts.get("devices"), dict) and facts.get("counts"))


def _change(field: str, before: Any, after: Any) -> dict[str, Any]:
    return {"field": field, "before": before, "after": after}


def _describe_changes(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    if old.get("name") != new.get("name"):
        changes.append(_change("name", old.get("name"), new.get("name")))
    if old.get("model") != new.get("model"):
        changes.append(_change("model", old.get("model"), new.get("model")))
    if old.get("ip") != new.get("ip"):
        changes.append(_change("ip", old.get("ip"), new.get("ip")))
    if old.get("firmware") != new.get("firmware"):
        changes.append(_change("firmware", old.get("firmware"), new.get("firmware")))
    if bool(old.get("online")) != bool(new.get("online")):
        changes.append(
            _change(
                "state",
                "online" if old.get("online") else "offline",
                "online" if new.get("online") else "offline",
            )
        )
    if int(old.get("ports") or 0) != int(new.get("ports") or 0):
        changes.append(_change("ports", old.get("ports"), new.get("ports")))
    return changes


def _item(kind: str, title: str, detail: str = "") -> dict[str, str]:
    return {"kind": kind, "title": title, "detail": detail}


def _display(field: str, value: Any) -> Any:
    if value is None or value == "":
        return "—"
    if field == "enabled":
        return "enabled" if value else "disabled"
    if field == "wired":
        return "wired" if value else "Wi-Fi"
    if field == "online":
        return "online" if value else "offline"
    return value


def diff(old: Optional[dict[str, Any]], new: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Compare two fact sheets. Returns display-ready groups and counts."""
    if not is_available(old):
        return {
            "available": False,
            "changed": None,
            "message": (
                "This version was saved before change tracking. Save a new version "
                "to compare the site against it."
            ),
            "summary": [],
            "groups": [],
        }
    new = new or {"devices": {}, "clients": {}, "networks": {}, "wlans": {}, "health": {}}
    old_devices: dict[str, dict] = old.get("devices") or {}
    new_devices: dict[str, dict] = new.get("devices") or {}
    old_clients: dict[str, dict] = old.get("clients") or {}
    new_clients: dict[str, dict] = new.get("clients") or {}

    groups: list[dict[str, Any]] = []
    totals = {
        "devices_added": 0,
        "devices_removed": 0,
        "devices_changed": 0,
        "clients_added": 0,
        "clients_removed": 0,
        "clients_changed": 0,
        "networks_added": 0,
        "networks_removed": 0,
        "networks_changed": 0,
        "wlans_added": 0,
        "wlans_removed": 0,
        "wlans_changed": 0,
        "health_changed": 0,
    }

    device_items: list[dict[str, str]] = []
    for mac in sorted(set(new_devices) - set(old_devices)):
        entry = new_devices[mac]
        totals["devices_added"] += 1
        device_items.append(
            _item(
                "added",
                entry.get("name") or mac or "Device",
                " · ".join(
                    part
                    for part in (
                        entry.get("model"),
                        entry.get("ip"),
                        "online" if entry.get("online") else "offline",
                    )
                    if part
                ),
            )
        )
    for mac in sorted(set(old_devices) - set(new_devices)):
        entry = old_devices[mac]
        totals["devices_removed"] += 1
        device_items.append(
            _item(
                "removed",
                entry.get("name") or mac or "Device",
                " · ".join(part for part in (entry.get("model"), entry.get("ip")) if part),
            )
        )
    for mac in sorted(set(old_devices) & set(new_devices)):
        changes = _describe_changes(old_devices[mac], new_devices[mac])
        if not changes:
            continue
        totals["devices_changed"] += 1
        device_items.append(
            _item(
                "changed",
                new_devices[mac].get("name") or mac or "Device",
                "; ".join(
                    f"{change['field']}: {change['before'] or '—'} → {change['after'] or '—'}"
                    for change in changes
                ),
            )
        )
    if device_items:
        groups.append({"id": "devices", "title": "Devices", "items": device_items})

    client_items: list[dict[str, str]] = []
    for mac in sorted(set(new_clients) - set(old_clients)):
        entry = new_clients[mac]
        totals["clients_added"] += 1
        client_items.append(
            _item(
                "added",
                entry.get("hostname") or mac or "Client",
                " · ".join(
                    part
                    for part in (
                        entry.get("ip"),
                        "Wi-Fi" if not entry.get("wired") else "wired",
                        entry.get("essid"),
                    )
                    if part
                ),
            )
        )
    for mac in sorted(set(old_clients) - set(new_clients)):
        entry = old_clients[mac]
        totals["clients_removed"] += 1
        client_items.append(
            _item(
                "removed",
                entry.get("hostname") or mac or "Client",
                " · ".join(
                    part
                    for part in (
                        entry.get("ip"),
                        "Wi-Fi" if not entry.get("wired") else "wired",
                    )
                    if part
                ),
            )
        )
    for mac in sorted(set(old_clients) & set(new_clients)):
        before, after = old_clients[mac], new_clients[mac]
        changes = [
            f"{field}: {_display(field, before.get(field))} → {_display(field, after.get(field))}"
            for field in ("hostname", "ip", "vlan", "essid", "wired", "online")
            if before.get(field) != after.get(field)
        ]
        if not changes:
            continue
        totals["clients_changed"] += 1
        client_items.append(
            _item(
                "changed",
                after.get("hostname") or mac or "Client",
                "; ".join(changes),
            )
        )
    if client_items:
        groups.append({"id": "clients", "title": "Clients", "items": client_items})

    network_items: list[dict[str, str]] = []
    old_networks: dict[str, dict] = old.get("networks") or {}
    new_networks: dict[str, dict] = new.get("networks") or {}
    for net_id in sorted(set(new_networks) - set(old_networks)):
        entry = new_networks[net_id]
        totals["networks_added"] += 1
        network_items.append(
            _item(
                "added",
                entry.get("name") or net_id,
                " · ".join(
                    part
                    for part in (
                        f"VLAN {entry.get('vlan')}" if entry.get("vlan") is not None else "",
                        entry.get("subnet"),
                    )
                    if part
                ),
            )
        )
    for net_id in sorted(set(old_networks) - set(new_networks)):
        entry = old_networks[net_id]
        totals["networks_removed"] += 1
        network_items.append(
            _item("removed", entry.get("name") or net_id, entry.get("subnet") or "")
        )
    for net_id in sorted(set(old_networks) & set(new_networks)):
        before, after = old_networks[net_id], new_networks[net_id]
        if before == after:
            continue
        changes = [
            f"{field}: {_display(field, before.get(field))} → {_display(field, after.get(field))}"
            for field in ("name", "vlan", "subnet", "enabled")
            if before.get(field) != after.get(field)
        ]
        if not changes:
            continue
        totals["networks_changed"] += 1
        network_items.append(
            _item("changed", after.get("name") or net_id, "; ".join(changes))
        )
    if network_items:
        groups.append({"id": "networks", "title": "Networks", "items": network_items})

    wlan_items: list[dict[str, str]] = []
    old_wlans: dict[str, dict] = old.get("wlans") or {}
    new_wlans: dict[str, dict] = new.get("wlans") or {}
    for wlan_id in sorted(set(old_wlans) | set(new_wlans)):
        before, after = old_wlans.get(wlan_id), new_wlans.get(wlan_id)
        if before == after:
            continue
        if before is None:
            kind, title = "added", (after or {}).get("name") or wlan_id
            detail = "enabled" if (after or {}).get("enabled") else "disabled"
        elif after is None:
            kind, title = "removed", before.get("name") or wlan_id
            detail = "removed from the controller"
        else:
            kind, title = "changed", after.get("name") or wlan_id
            detail = "; ".join(
                f"{field}: {_display(field, before.get(field))} → {_display(field, after.get(field))}"
                for field in ("name", "enabled", "security", "vlan")
                if before.get(field) != after.get(field)
            )
        if kind == "added":
            totals["wlans_added"] += 1
        elif kind == "removed":
            totals["wlans_removed"] += 1
        else:
            totals["wlans_changed"] += 1
        wlan_items.append(_item(kind, title, detail))
    if wlan_items:
        groups.append({"id": "wlans", "title": "Wi-Fi networks", "items": wlan_items})

    health_items: list[dict[str, str]] = []
    old_health: dict[str, str] = old.get("health") or {}
    new_health: dict[str, str] = new.get("health") or {}
    for name in sorted(set(old_health) | set(new_health)):
        before, after = old_health.get(name), new_health.get(name)
        if before == after:
            continue
        totals["health_changed"] += 1
        health_items.append(
            _item(
                "changed",
                name,
                f"{before or 'not reported'} → {after or 'not reported'}",
            )
        )
    if health_items:
        groups.append({"id": "health", "title": "Health", "items": health_items})

    summary: list[dict[str, Any]] = []
    for label, key, tone in (
        ("Device added", "devices_added", "warn"),
        ("Device removed", "devices_removed", "warn"),
        ("Device changed", "devices_changed", "muted"),
        ("Client added", "clients_added", "muted"),
        ("Client removed", "clients_removed", "muted"),
        ("Client changed", "clients_changed", "muted"),
        ("Network added", "networks_added", "muted"),
        ("Network removed", "networks_removed", "muted"),
        ("Network changed", "networks_changed", "muted"),
        ("Wi-Fi added", "wlans_added", "muted"),
        ("Wi-Fi removed", "wlans_removed", "muted"),
        ("Wi-Fi changed", "wlans_changed", "muted"),
        ("Health changed", "health_changed", "muted"),
    ):
        value = totals[key]
        if value:
            summary.append(
                {
                    "label": label + ("s" if value != 1 else ""),
                    "value": value,
                    "tone": tone,
                }
            )

    change_count = sum(
        totals[key]
        for key in (
            "devices_added",
            "devices_removed",
            "devices_changed",
            "clients_added",
            "clients_removed",
            "clients_changed",
            "networks_added",
            "networks_removed",
            "networks_changed",
            "wlans_added",
            "wlans_removed",
            "wlans_changed",
            "health_changed",
        )
    )
    if change_count:
        headline = (
            f"{change_count} change{'s' if change_count != 1 else ''} since this save"
        )
    else:
        headline = "No topology changes since this save"
    return {
        "available": True,
        "changed": bool(change_count),
        "message": "",
        "headline": headline,
        "counts": totals,
        "summary": summary,
        "groups": groups,
    }

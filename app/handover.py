"""One-click handover pack: a zip with everything a client needs.

The pack is assembled in memory so nothing is written to disk. It contains the
editable draw.io file, an SVG preview, the branded site report in HTML and
Markdown, CSV exports of the inventory, and machine-readable metadata.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime, timezone
from typing import Any

from app import preview, versions
from app.graph import Graph
from app.models import Snapshot


def _base(snapshot: Snapshot) -> str:
    safe = "".join(
        char if char.isalnum() or char in "-_" else "-"
        for char in (snapshot.site_name or snapshot.site or "site")
    )
    while "--" in safe:
        safe = safe.replace("--", "-")
    safe = safe.strip("-")
    return safe or "site"


def _csv(headers: list[str], rows: list[list[Any]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    # Excel opens UTF-8 CSV correctly with a BOM; other tools ignore it.
    return buffer.getvalue().encode("utf-8-sig")


def _device_csv(snapshot: Snapshot) -> bytes:
    rows = [
        [
            device.name,
            device.mac,
            device.model,
            device.model_name,
            device.family,
            device.ip,
            "online" if device.online else "offline",
            device.version,
            device.firmware_latest,
            "yes" if device.firmware_update else "",
            round(float(device.cpu), 1) if device.cpu is not None else "",
            round(float(device.memory), 1) if device.memory is not None else "",
            round(float(device.temperature), 1) if device.temperature is not None else "",
            round(float(device.poe_used or 0.0), 1),
            round(float(device.poe_budget or 0.0), 1),
            len(device.ports or []),
        ]
        for device in sorted(snapshot.devices, key=lambda item: (item.name or "").lower())
    ]
    return _csv(
        [
            "Name",
            "MAC",
            "Model",
            "Model name",
            "Family",
            "IP",
            "State",
            "Firmware",
            "Latest firmware",
            "Update available",
            "CPU %",
            "Memory %",
            "Temperature C",
            "PoE used W",
            "PoE budget W",
            "Ports",
        ],
        rows,
    )


def _client_csv(snapshot: Snapshot) -> bytes:
    device_names = {
        (device.mac or "").lower(): device.name or device.mac for device in snapshot.devices
    }
    rows = []
    for client in sorted(snapshot.clients, key=lambda item: (item.display_name or "").lower()):
        if client.wired:
            via = device_names.get((client.switch_mac or "").lower(), client.switch_mac or "")
            port = client.switch_port
            connection = f"{via} port {port}" if via and port else via
        else:
            connection = device_names.get((client.ap_mac or "").lower(), client.ap_mac or "")
        rows.append(
            [
                client.display_name,
                client.mac,
                client.ip,
                "wired" if client.wired else "wireless",
                connection,
                client.essid,
                client.vlan,
                client.signal,
                "online" if client.online else "offline",
            ]
        )
    return _csv(
        [
            "Hostname",
            "MAC",
            "IP",
            "Link",
            "Connected via",
            "SSID",
            "VLAN",
            "Signal dBm",
            "State",
        ],
        rows,
    )


def _network_csv(snapshot: Snapshot) -> bytes:
    rows = [
        [
            network.name,
            network.vlan,
            network.purpose,
            network.subnet,
            network.gateway,
            "yes" if network.dhcp_enabled else "",
            network.dhcp_start,
            network.dhcp_stop,
            ", ".join(network.dns),
            network.domain,
            "enabled" if network.enabled else "disabled",
        ]
        for network in sorted(snapshot.networks, key=lambda item: (item.name or "").lower())
    ]
    return _csv(
        [
            "Network",
            "VLAN",
            "Purpose",
            "Subnet",
            "Gateway",
            "DHCP",
            "DHCP start",
            "DHCP stop",
            "DNS",
            "Domain",
            "State",
        ],
        rows,
    )


def _wlan_csv(snapshot: Snapshot) -> bytes:
    rows = [
        [
            wlan.name,
            "enabled" if wlan.enabled else "disabled",
            wlan.security,
            wlan.vlan,
            wlan.band,
            "yes" if wlan.guest else "",
            "yes" if wlan.hidden else "",
            wlan.mac_filter,
        ]
        for wlan in sorted(snapshot.wlans, key=lambda item: (item.name or "").lower())
    ]
    return _csv(
        ["SSID", "State", "Security", "VLAN", "Band", "Guest", "Hidden", "MAC filter"],
        rows,
    )


def build_pack(
    snapshot: Snapshot,
    graph: Graph,
    xml: str,
    report_data: dict[str, Any],
    *,
    app_version: str,
    theme: str = "light",
) -> bytes:
    """Return the zip bytes for one site."""
    from app import report as report_mod  # local import keeps startup light

    base = _base(snapshot)
    generated = snapshot.generated_at or datetime.now(timezone.utc)
    metadata = {
        "app": "UniMapper",
        "version": app_version,
        "generated_at": generated.isoformat(),
        "site": snapshot.site,
        "site_name": snapshot.site_name,
        "controller": snapshot.controller,
        "mode": snapshot.mode,
        "revision": versions.snapshot_revision(snapshot),
        "stats": graph.stats,
        "warnings": list(snapshot.warnings),
        "branding": report_data.get("branding", {}),
        "counts": {
            "devices": len(snapshot.devices),
            "clients": len(snapshot.clients),
            "networks": len(snapshot.networks),
            "wlans": len(snapshot.wlans),
            "firewall_rules": len(snapshot.firewall_rules),
        },
    }
    readme = "\n".join(
        [
            f"UniMapper handover pack — {snapshot.site_name or snapshot.site}",
            "",
            f"Generated: {generated.isoformat()}",
            f"Controller: {snapshot.controller or '-'} ({snapshot.mode})",
            f"UniMapper: {app_version}",
            "",
            "Contents",
            "--------",
            f"{base}-topology.drawio   Editable draw.io diagram",
            f"{base}-topology.svg      Scalable preview",
            f"{base}-report.html       Branded site report (print to PDF)",
            f"{base}-report.md         Markdown report",
            "devices.csv             Device inventory",
            "clients.csv             Connected clients",
            "networks.csv            Networks and VLANs",
            "wlans.csv               Wi-Fi networks",
            "metadata.json           Machine-readable summary",
            "",
            "Verify configuration changes against the controller before relying on",
            "this pack. The report contains network configuration and client",
            "information; share it only with authorised recipients.",
            "",
        ]
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", readme)
        archive.writestr(f"{base}-topology.drawio", xml)
        archive.writestr(f"{base}-topology.svg", preview.emit_svg(graph, theme=theme))
        archive.writestr(f"{base}-report.html", report_mod.to_html(report_data))
        archive.writestr(f"{base}-report.md", report_mod.to_markdown(report_data))
        archive.writestr("devices.csv", _device_csv(snapshot))
        archive.writestr("clients.csv", _client_csv(snapshot))
        archive.writestr("networks.csv", _network_csv(snapshot))
        archive.writestr("wlans.csv", _wlan_csv(snapshot))
        archive.writestr(
            "metadata.json",
            json.dumps(metadata, indent=2, sort_keys=True, default=str),
        )
    return buffer.getvalue()


def filename(snapshot: Snapshot, *, now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d")
    return f"unimapper-{_base(snapshot)}-{stamp}.zip"

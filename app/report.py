"""Support handover report built from one normalized controller snapshot."""

from __future__ import annotations

import html
from collections import Counter
from typing import Any, Iterable

from app import __version__, catalog
from app.models import Client, Network, Snapshot


def _text(value: Any, fallback: str = "—") -> str:
    text = str(value if value is not None else "").strip()
    return text or fallback


def _uptime(seconds: int) -> str:
    seconds = max(0, int(seconds or 0))
    if not seconds:
        return "—"
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _purpose(value: str) -> str:
    labels = {
        "corporate": "Corporate",
        "guest": "Guest",
        "wan": "WAN",
        "vlan-only": "VLAN only",
        "remote-user-vpn": "VPN",
        "site-vpn": "Site VPN",
    }
    text = (value or "").strip()
    return labels.get(text.lower(), text.replace("-", " ").title() or "—")


def _network_label(network: Network | None, vlan: int | None) -> str:
    if network:
        return network.name
    if vlan is not None:
        return f"VLAN {vlan}"
    return "Unassigned"


def _network_for(client: Client, net_by_id: dict[str, Network], net_by_vlan: dict[int, Network]) -> Network | None:
    network = net_by_id.get(client.network_id) if client.network_id else None
    if not network and client.vlan is not None:
        network = net_by_vlan.get(client.vlan)
    return network


def _health_tone(status: str) -> str:
    value = (status or "").lower()
    if value in ("ok", "up", "connected", "good", "online"):
        return "ok"
    if value in ("warn", "warning", "degraded"):
        return "warn"
    if value:
        return "error"
    return "muted"


def _device_uplink(device, device_names: dict[str, str]) -> str:
    uplink = device.uplink
    if not uplink:
        return "—"
    if uplink.type == "wireless":
        signal = f" · {uplink.rssi} dBm" if uplink.rssi is not None else ""
        return f"Wireless{signal}"
    parent = device_names.get((uplink.parent_mac or "").lower(), "")
    port = uplink.remote_port or uplink.port_idx
    if parent and port:
        return f"{parent} Port {port}"
    if parent:
        return parent
    if port:
        return f"Port {port}"
    return "Wired"


def _client_via(client: Client, device_names: dict[str, str]) -> str:
    if client.wired:
        switch = device_names.get((client.switch_mac or "").lower(), "")
        if switch and client.switch_port:
            return f"{switch} Port {client.switch_port}"
        if client.switch_port:
            return f"Port {client.switch_port}"
        return "Wired"
    ap = device_names.get((client.ap_mac or "").lower(), "")
    return ap or "Wireless"


def _firmware_label(device) -> str:
    version = _text(device.version)
    latest = (device.firmware_latest or "").strip()
    if device.firmware_update:
        if latest and latest != device.version:
            return f"{version} → {latest}" if device.version else f"Update to {latest}"
        return f"{version} · update available" if device.version else "Update available"
    return version


def _load_label(device) -> str:
    bits = []
    if device.cpu is not None:
        bits.append(f"{device.cpu:.0f}% CPU")
    if device.memory is not None:
        bits.append(f"{device.memory:.0f}% RAM")
    return " · ".join(bits) or "—"


def _temperature_label(device) -> str:
    return f"{device.temperature:.0f} °C" if device.temperature else "—"


def _device_poe_used(device) -> float:
    if device.poe_used:
        return device.poe_used
    return sum(float(port.poe_power or 0.0) for port in device.ports)


def _poe_label(device) -> str:
    used = _device_poe_used(device)
    if device.poe_budget:
        percent = used / device.poe_budget * 100 if device.poe_budget else 0
        return f"{used:.1f} / {device.poe_budget:.0f} W ({percent:.0f}%)"
    if used:
        return f"{used:.1f} W"
    return "—"


def _port_health_label(device) -> str:
    errors = sum(port.errors for port in device.ports)
    drops = sum(port.drops for port in device.ports)
    bits = []
    if errors:
        bits.append(f"{errors:,} err")
    if drops:
        bits.append(f"{drops:,} drop")
    return " · ".join(bits) or "—"


def _section(
    section_id: str,
    title: str,
    note: str,
    headers: list[str],
    rows: Iterable[list[str]],
) -> dict:
    return {
        "id": section_id,
        "title": title,
        "note": note,
        "headers": headers,
        "rows": list(rows),
    }


def _support_checks(snapshot: Snapshot) -> list[list[str]]:
    """Actionable findings for whoever picks this site up next."""
    checks: list[list[str]] = []
    for device in snapshot.devices:
        if not device.online:
            state = "Not adopted" if not device.adopted else "Offline"
            checks.append(
                [
                    state,
                    device.name or device.mac,
                    f"{_text(device.model_name or device.model)} · {_text(device.ip)}",
                ]
            )
        if device.firmware_update:
            detail = (
                f"{_text(device.version)} → {device.firmware_latest}"
                if device.firmware_latest and device.firmware_latest != device.version
                else "update available"
            )
            checks.append(["Firmware update", device.name or device.mac, detail])
        if device.temperature is not None and device.temperature >= 75:
            checks.append(
                ["High temperature", device.name or device.mac, _temperature_label(device)]
            )
        used = _device_poe_used(device)
        if device.poe_budget and used / device.poe_budget >= 0.9:
            checks.append(
                [
                    "PoE budget nearly full",
                    device.name or device.mac,
                    f"{used:.1f} / {device.poe_budget:.0f} W",
                ]
            )
    for wlan in snapshot.wlans:
        if not wlan.enabled:
            continue
        security = (wlan.security or "").strip().lower()
        if security in ("", "open", "none"):
            network = snapshot.network_by_id(wlan.network_id)
            checks.append(
                [
                    "Open Wi-Fi",
                    wlan.name,
                    f"{_network_label(network, wlan.vlan)} · no encryption",
                ]
            )
        elif "wep" in security:
            checks.append(["Weak Wi-Fi security", wlan.name, wlan.security])
    for network in snapshot.networks:
        if network.dhcp_enabled and not (network.dhcp_start and network.dhcp_stop):
            checks.append(
                ["Incomplete DHCP range", network.name, _text(network.subnet)]
            )
    for rule in snapshot.firewall_rules:
        if not rule.enabled:
            checks.append(
                [
                    "Firewall rule disabled",
                    rule.name,
                    f"{_text(rule.ruleset)} · {_text(rule.action)}",
                ]
            )
    return checks


def build_report(snapshot: Snapshot) -> dict:
    net_by_id = {network.id: network for network in snapshot.networks}
    net_by_vlan = {
        network.vlan: network
        for network in snapshot.networks
        if network.vlan is not None
    }
    device_names = {
        (device.mac or "").lower(): device.name or device.mac
        for device in snapshot.devices
    }
    client_networks = Counter()
    for client in snapshot.clients:
        network = _network_for(client, net_by_id, net_by_vlan)
        client_networks[network.id if network else f"vlan:{client.vlan}"] += 1

    total_devices = len(snapshot.devices)
    online_devices = sum(1 for device in snapshot.devices if device.online)
    wired_clients = sum(1 for client in snapshot.clients if client.wired)
    wireless_clients = len(snapshot.clients) - wired_clients
    poe_watts = sum(_device_poe_used(device) for device in snapshot.devices)
    poe_budget = sum(device.poe_budget for device in snapshot.devices)
    poe_ports = sum(
        1
        for device in snapshot.devices
        for port in device.ports
        if float(port.poe_power or 0.0) > 0
    )
    enabled_wlans = sum(1 for wlan in snapshot.wlans if wlan.enabled)
    enabled_rules = sum(1 for rule in snapshot.firewall_rules if rule.enabled)
    firmware_updates = sum(1 for device in snapshot.devices if device.firmware_update)
    health_issues = sum(
        1
        for item in snapshot.health
        if _health_tone(item.status) in ("warn", "error")
    )

    summary = [
        {
            "label": "Devices",
            "value": str(total_devices),
            "hint": f"{online_devices} online · {total_devices - online_devices} offline",
        },
        {
            "label": "Clients",
            "value": str(len(snapshot.clients)),
            "hint": f"{wired_clients} wired · {wireless_clients} Wi-Fi",
        },
        {
            "label": "Networks",
            "value": str(len(snapshot.networks)),
            "hint": f"{sum(1 for network in snapshot.networks if network.dhcp_enabled)} with DHCP",
        },
        {
            "label": "SSIDs",
            "value": str(len(snapshot.wlans)),
            "hint": f"{enabled_wlans} enabled",
        },
        {
            "label": "Firewall rules",
            "value": str(len(snapshot.firewall_rules)),
            "hint": f"{enabled_rules} enabled",
        },
        {
            "label": "Firmware updates",
            "value": str(firmware_updates),
            "hint": "updates available" if firmware_updates else "all current",
        },
        {
            "label": "PoE draw",
            "value": f"{poe_watts:.1f} W",
            "hint": (
                f"of {poe_budget:.0f} W budget"
                if poe_budget
                else f"{poe_ports} powered port(s)"
            ),
        },
        {
            "label": "Health checks",
            "value": str(health_issues),
            "hint": "warnings or errors" if health_issues else "all clear",
        },
    ]

    health_section = _section(
        "health",
        "Health and WAN",
        "Subsystem health exactly as the controller reported it.",
        ["Subsystem", "Status", "Detail", "Uptime"],
        [
            [
                item.name,
                item.status.title() or "Unknown",
                _text(item.detail),
                _uptime(item.uptime),
            ]
            for item in snapshot.health
        ],
    )

    check_rows = _support_checks(snapshot)
    checks_section = _section(
        "checks",
        "Support checks",
        "Findings worth confirming with the site owner before making changes.",
        ["Check", "Item", "Detail"],
        check_rows,
    )

    network_section = _section(
        "networks",
        "Networks and VLANs",
        "Subnets, gateways, DHCP ranges, DNS and domain settings.",
        [
            "Network",
            "VLAN",
            "Purpose",
            "Subnet",
            "Gateway",
            "DHCP range",
            "DNS",
            "Domain",
            "Clients",
            "State",
        ],
        [
            [
                network.name,
                str(network.vlan) if network.vlan is not None else "—",
                _purpose(network.purpose),
                _text(network.subnet),
                _text(network.gateway),
                (
                    f"{network.dhcp_start} – {network.dhcp_stop}"
                    if network.dhcp_enabled and (network.dhcp_start or network.dhcp_stop)
                    else ("Enabled" if network.dhcp_enabled else "Disabled")
                ),
                ", ".join(network.dns) if network.dns else "Auto",
                _text(network.domain),
                str(client_networks.get(network.id, 0)),
                "Enabled" if network.enabled else "Disabled",
            ]
            for network in sorted(
                snapshot.networks,
                key=lambda item: (
                    item.vlan is None,
                    item.vlan or 0,
                    item.name.lower(),
                ),
            )
        ],
    )

    wlan_clients = Counter(
        (client.essid or "").strip()
        for client in snapshot.clients
        if not client.wired
    )
    wlan_section = _section(
        "wlans",
        "Wi-Fi SSIDs",
        "Security mode, band, VLAN and client counts for every configured SSID.",
        [
            "SSID",
            "State",
            "Security",
            "Band",
            "Network",
            "VLAN",
            "Guest",
            "Hidden",
            "MAC filter",
            "Clients",
        ],
        [
            [
                wlan.name,
                "Enabled" if wlan.enabled else "Disabled",
                _text(wlan.security),
                _text(wlan.band),
                _network_label(net_by_id.get(wlan.network_id), wlan.vlan),
                str(wlan.vlan) if wlan.vlan is not None else "—",
                "Yes" if wlan.guest else "No",
                "Yes" if wlan.hidden else "No",
                _text(wlan.mac_filter, "Off"),
                str(wlan_clients.get(wlan.name, 0)),
            ]
            for wlan in snapshot.wlans
        ],
    )

    firewall_section = _section(
        "firewall",
        "Firewall rules",
        "Enabled and disabled rules, including zone policies where the controller exposes them.",
        [
            "State",
            "Action",
            "Scope",
            "Rule",
            "Protocol",
            "Source",
            "Destination",
            "Port",
            "Description",
        ],
        [
            [
                "Enabled" if rule.enabled else "Disabled",
                _text(rule.action),
                _text(rule.ruleset),
                _text(rule.name),
                _text(rule.protocol),
                _text(rule.source, "Any"),
                _text(rule.destination, "Any"),
                _text(rule.port, "Any"),
                _text(rule.description),
            ]
            for rule in snapshot.firewall_rules
        ],
    )

    device_section = _section(
        "devices",
        "Device inventory",
        "Adoption state, firmware, load, temperature, uplink, port health and PoE draw.",
        [
            "Device",
            "Model",
            "IP",
            "MAC",
            "State",
            "Firmware",
            "Uptime",
            "Load",
            "Temp",
            "Uplink",
            "Ports",
            "PoE",
            "Errors",
            "Tags",
        ],
        [
            [
                device.name or device.mac,
                _text(device.model_name or device.model),
                _text(device.ip),
                _text(device.mac.upper()),
                "Online" if device.online else "Offline",
                _firmware_label(device),
                _uptime(device.uptime),
                _load_label(device),
                _temperature_label(device),
                _device_uplink(device, device_names),
                (
                    f"{sum(1 for port in device.ports if port.up)}/{len(device.ports)} up"
                    if device.ports
                    else "—"
                ),
                _poe_label(device),
                _port_health_label(device),
                ", ".join(device.tags) if device.tags else "—",
            ]
            for device in sorted(
                snapshot.devices,
                key=lambda item: (
                    catalog.family_rank(item.family),
                    (item.name or item.mac).lower(),
                ),
            )
        ],
    )

    client_rows = []
    for client in sorted(
        snapshot.clients,
        key=lambda item: (not item.wired, (item.hostname or item.ip or item.mac).lower()),
    ):
        network = _network_for(client, net_by_id, net_by_vlan)
        client_rows.append(
            [
                client.hostname or client.mac,
                _text(client.ip),
                _text(client.mac.upper()),
                "Wired" if client.wired else "Wi-Fi",
                _client_via(client, device_names),
                _network_label(network, client.vlan),
                str(client.vlan) if client.vlan is not None else "—",
                _text(client.essid),
                f"{client.signal} dBm" if client.signal is not None else "—",
            ]
        )
    client_section = _section(
        "clients",
        "Client inventory",
        "Where each client is connected, its VLAN, SSID and signal.",
        ["Hostname", "IP", "MAC", "Link", "Connected via", "Network", "VLAN", "SSID", "Signal"],
        client_rows,
    )

    sections = [
        health_section,
        checks_section,
        network_section,
        wlan_section,
        firewall_section,
        device_section,
        client_section,
    ]
    if not snapshot.health:
        sections.remove(health_section)
    if not check_rows:
        sections.remove(checks_section)

    meta = {
        "app": "UniMapper",
        "version": __version__,
        "site": snapshot.site_name or snapshot.site,
        "site_id": snapshot.site,
        "controller": snapshot.controller,
        "mode": snapshot.mode,
        "generated_at": snapshot.generated_at.isoformat(),
    }

    return {
        "meta": meta,
        "summary": summary,
        "sections": sections,
        "warnings": list(snapshot.warnings),
    }


def _md_cell(value: Any) -> str:
    text = str(value if value is not None else "—") or "—"
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return "_No data was returned by the controller._\n"
    lines = [
        "| " + " | ".join(_md_cell(header) for header in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_md_cell(value) for value in row) + " |")
    return "\n".join(lines) + "\n"


def to_markdown(report: dict) -> str:
    meta = report["meta"]
    lines = [
        f"# {meta['site']} site report",
        "",
        f"- **Generated:** {meta['generated_at']}",
        f"- **Controller:** {meta['controller'] or '—'}",
        f"- **Mode:** {meta['mode'] or '—'}",
        f"- **UniMapper:** {meta['version']}",
        "",
    ]
    for item in report["summary"]:
        lines.append(f"- **{item['label']}:** {item['value']} ({item['hint']})")
    lines.append("")
    for section in report["sections"]:
        lines.append(f"## {section['title']}")
        lines.append("")
        if section.get("note"):
            lines.append(section["note"])
            lines.append("")
        lines.append(_md_table(section["headers"], section["rows"]))
    if report["warnings"]:
        lines.append("## Report warnings")
        lines.append("")
        lines.extend(f"- {warning}" for warning in report["warnings"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else "—") or "—")


def _html_table(headers: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return '<p class="empty">No data was returned by the controller.</p>'
    head = "".join(f"<th>{_e(header)}</th>" for header in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{_e(value)}</td>" for value in row) + "</tr>"
        for row in rows
    )
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def to_html(report: dict) -> str:
    meta = report["meta"]
    title = f"{meta['site']} site report"
    summary = "".join(
        '<div class="tile">'
        f'<span class="tile-label">{_e(item["label"])}</span>'
        f'<strong>{_e(item["value"])}</strong>'
        f'<span class="tile-hint">{_e(item["hint"])}</span>'
        "</div>"
        for item in report["summary"]
    )
    sections = "".join(
        "<section>"
        f"<h2>{_e(section['title'])}</h2>"
        f"<p class=\"note\">{_e(section['note'])}</p>"
        f"{_html_table(section['headers'], section['rows'])}"
        "</section>"
        for section in report["sections"]
    )
    warnings = ""
    if report["warnings"]:
        items = "".join(f"<li>{_e(warning)}</li>" for warning in report["warnings"])
        warnings = f"<section><h2>Report warnings</h2><ul>{items}</ul></section>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(title)}</title>
<style>
  :root {{ color-scheme: light; }}
  @page {{ size: A4 landscape; margin: 12mm; }}
  body {{ margin: 0; padding: 28px; background: #f1f5f9; color: #0f172a;
         font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  .page {{ max-width: 1200px; margin: 0 auto; background: #fff; border: 1px solid #dbe3ee;
          border-radius: 14px; padding: 28px 32px 40px; box-shadow: 0 10px 35px rgba(15,23,42,.08); }}
  header {{ border-bottom: 2px solid #0b5fff; padding-bottom: 14px; margin-bottom: 20px; }}
  h1 {{ margin: 0 0 5px; font-size: 26px; letter-spacing: -.02em; }}
  .meta {{ color: #475569; font-size: 12px; line-height: 1.6; }}
  .summary {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
             gap: 10px; margin: 18px 0 8px; }}
  .tile {{ border: 1px solid #dbe3ee; border-radius: 10px; padding: 11px 12px; background: #f8fafc; }}
  .tile-label {{ display: block; color: #64748b; font-size: 10px; font-weight: 700;
                letter-spacing: .07em; text-transform: uppercase; }}
  .tile strong {{ display: block; font-size: 20px; margin: 3px 0 1px; }}
  .tile-hint {{ display: block; color: #64748b; font-size: 10.5px; }}
  section {{ margin-top: 26px; page-break-inside: auto; }}
  h2 {{ margin: 0 0 4px; font-size: 16px; }}
  .note {{ margin: 0 0 10px; color: #64748b; font-size: 11.5px; }}
  .table-wrap {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
  th {{ text-align: left; color: #475569; background: #f1f5f9; font-size: 10px;
       letter-spacing: .04em; text-transform: uppercase; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; vertical-align: top; }}
  tbody tr:nth-child(even) {{ background: #f8fafc; }}
  tbody tr {{ page-break-inside: avoid; }}
  .empty {{ color: #64748b; font-size: 12px; font-style: italic; }}
  footer {{ margin-top: 30px; padding-top: 12px; border-top: 1px solid #e2e8f0;
           color: #94a3b8; font-size: 10px; }}
  @media print {{
    body {{ padding: 0; background: #fff; }}
    .page {{ border: 0; box-shadow: none; max-width: none; padding: 0; }}
    .table-wrap {{ overflow: visible; }}
  }}
</style>
</head>
<body>
<div class="page">
  <header>
    <h1>{_e(title)}</h1>
    <div class="meta">
      Generated {_e(meta['generated_at'])} · Controller {_e(meta['controller'])} ·
      Mode {_e(meta['mode'])} · UniMapper {_e(meta['version'])}
    </div>
  </header>
  <div class="summary">{summary}</div>
  {sections}
  {warnings}
  <footer>Generated by UniMapper. Verify configuration changes against the controller before relying on this report.</footer>
</div>
</body>
</html>
"""


def filename(snapshot: Snapshot, extension: str) -> str:
    safe = "".join(
        char if char.isalnum() or char in "-_." else "-"
        for char in (snapshot.site_name or snapshot.site or "site")
    ).strip("-")
    return f"{safe or 'site'}-report.{extension}"

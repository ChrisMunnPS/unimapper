"""Support handover report built from one normalized controller snapshot."""

from __future__ import annotations

import base64
import html
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from app import __version__, catalog
from app.health import tone as _health_tone
from app.models import Client, Network, Snapshot


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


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


def _stamp(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return "—"
    try:
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is not None:
            moment = moment.astimezone(timezone.utc)
        return moment.strftime("%d %b %Y, %H:%M UTC")
    except ValueError:
        return text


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


def _ports_label(device) -> str:
    if not device.ports:
        return "-"
    up = sum(1 for port in device.ports if port.up)
    trunk = sum(1 for port in device.ports if port.tagged_vlans)
    lag = sum(1 for port in device.ports if port.lag)
    blocked = sum(
        1
        for port in device.ports
        if (port.stp_state or "").lower() in ("blocking", "discarding")
    )
    disabled = sum(1 for port in device.ports if port.disabled)
    bits = [f"{up}/{len(device.ports)} up"]
    if trunk:
        bits.append(f"{trunk} trunk port" + ("" if trunk == 1 else "s"))
    if lag:
        bits.append(f"{lag} LAG member" + ("" if lag == 1 else "s"))
    if blocked:
        bits.append(f"{blocked} blocked")
    if disabled:
        bits.append(f"{disabled} disabled")
    vlans: set[int] = set()
    for port in device.ports:
        if port.vlan is not None:
            vlans.add(int(port.vlan))
        for tagged in port.tagged_vlans:
            vlans.add(int(tagged))
    if vlans:
        bits.append("VLANs " + ",".join(str(vlan) for vlan in sorted(vlans)))
    return " · ".join(bits)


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


_SEVERITY_RANK = {"high": 3, "medium": 2, "low": 1}
_SEVERITY_PRIORITY = {"high": "High", "medium": "Medium", "low": "Low"}
_SEVERITY_DEDUCTION = {"high": 15, "medium": 6, "low": 2}
_RECOMMENDATION_TITLES = {
    "Offline": "Restore offline devices",
    "Not adopted": "Finish adopting devices",
    "Firmware update": "Apply firmware updates",
    "High temperature": "Investigate high temperatures",
    "PoE budget nearly full": "Free up PoE headroom",
    "Open Wi-Fi": "Secure open Wi-Fi",
    "Weak Wi-Fi security": "Replace weak Wi-Fi security",
    "Incomplete DHCP range": "Fix incomplete DHCP ranges",
    "Firewall rule disabled": "Review disabled firewall rules",
    "Controller health": "Review controller health warnings",
}


def _finding(
    check: str,
    item: str,
    detail: str,
    severity: str,
    *,
    in_checks: bool = True,
) -> dict:
    return {
        "check": check,
        "item": item,
        "detail": detail,
        "severity": severity,
        "in_checks": in_checks,
    }


def _findings(snapshot: Snapshot) -> list[dict]:
    """Actionable findings for whoever picks this site up next."""
    findings: list[dict] = []
    for item in snapshot.health:
        tone = _health_tone(item.status)
        if tone in ("warn", "error"):
            findings.append(
                _finding(
                    "Controller health",
                    item.name,
                    _text(item.detail),
                    "high" if tone == "error" else "medium",
                    in_checks=False,
                )
            )
    for device in snapshot.devices:
        if not device.online:
            state = "Not adopted" if not device.adopted else "Offline"
            findings.append(
                _finding(
                    state,
                    device.name or device.mac,
                    f"{_text(device.model_name or device.model)} · {_text(device.ip)}",
                    "high",
                )
            )
        if device.firmware_update:
            detail = (
                f"{_text(device.version)} → {device.firmware_latest}"
                if device.firmware_latest and device.firmware_latest != device.version
                else "update available"
            )
            findings.append(
                _finding(
                    "Firmware update",
                    device.name or device.mac,
                    detail,
                    "low",
                )
            )
        if device.temperature is not None and device.temperature >= 75:
            findings.append(
                _finding(
                    "High temperature",
                    device.name or device.mac,
                    _temperature_label(device),
                    "medium",
                )
            )
        used = _device_poe_used(device)
        if device.poe_budget and used / device.poe_budget >= 0.9:
            findings.append(
                _finding(
                    "PoE budget nearly full",
                    device.name or device.mac,
                    f"{used:.1f} / {device.poe_budget:.0f} W",
                    "medium",
                )
            )
    for wlan in snapshot.wlans:
        if not wlan.enabled:
            continue
        security = (wlan.security or "").strip().lower()
        if security in ("", "open", "none"):
            network = snapshot.network_by_id(wlan.network_id)
            findings.append(
                _finding(
                    "Open Wi-Fi",
                    wlan.name,
                    f"{_network_label(network, wlan.vlan)} · no encryption",
                    "high",
                )
            )
        elif "wep" in security:
            findings.append(
                _finding("Weak Wi-Fi security", wlan.name, wlan.security, "high")
            )
    for network in snapshot.networks:
        if network.dhcp_enabled and not (network.dhcp_start and network.dhcp_stop):
            findings.append(
                _finding(
                    "Incomplete DHCP range",
                    network.name,
                    _text(network.subnet),
                    "medium",
                )
            )
    for rule in snapshot.firewall_rules:
        if not rule.enabled:
            findings.append(
                _finding(
                    "Firewall rule disabled",
                    rule.name,
                    f"{_text(rule.ruleset)} · {_text(rule.action)}",
                    "low",
                )
            )
    return findings


def _support_checks(findings: list[dict]) -> list[list[str]]:
    return [
        [finding["check"], finding["item"], finding["detail"]]
        for finding in findings
        if finding["in_checks"]
    ]


def _score(findings: list[dict]) -> dict:
    deduction = sum(
        _SEVERITY_DEDUCTION.get(finding["severity"], 0) for finding in findings
    )
    value = max(0, 100 - deduction)
    counts = {
        severity: sum(1 for finding in findings if finding["severity"] == severity)
        for severity in ("high", "medium", "low")
    }
    if value >= 90:
        grade, tone = "Excellent", "ok"
    elif value >= 75:
        grade, tone = "Good", "ok"
    elif value >= 60:
        grade, tone = "Fair", "warn"
    else:
        grade, tone = "Needs attention", "error"

    if counts["high"]:
        headline = "Immediate attention recommended"
    elif counts["medium"]:
        headline = "Minor issues worth reviewing"
    elif counts["low"]:
        headline = "Site is in good shape"
    else:
        headline = "No issues detected"

    if findings:
        parts = [
            _plural(counts[severity], f"{severity}-priority finding")
            for severity in ("high", "medium", "low")
            if counts[severity]
        ]
        if len(parts) == 1:
            detail = parts[0]
        else:
            detail = ", ".join(parts[:-1]) + " and " + parts[-1]
    else:
        detail = "All automated support checks passed."
    return {
        "value": value,
        "grade": grade,
        "tone": tone,
        "headline": headline,
        "detail": detail,
        "counts": counts,
    }


def _recommendations(findings: list[dict]) -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for finding in findings:
        grouped.setdefault(finding["check"], []).append(finding)
    recommendations = []
    for check, items in grouped.items():
        severity = max(items, key=lambda item: _SEVERITY_RANK[item["severity"]])[
            "severity"
        ]
        names = [item["item"] for item in items]
        visible = ", ".join(names[:3])
        if len(names) > 3:
            visible += f" +{len(names) - 3} more"
        recommendations.append(
            {
                "priority": _SEVERITY_PRIORITY[severity],
                "tone": severity,
                "severity": severity,
                "title": _RECOMMENDATION_TITLES.get(check, check),
                "count": len(items),
                "items": names,
                "detail": f"{_plural(len(items), 'item')}: {visible}",
            }
        )
    recommendations.sort(
        key=lambda item: (
            -_SEVERITY_RANK[item["severity"]],
            -item["count"],
            item["title"],
        )
    )
    if not recommendations:
        recommendations.append(
            {
                "priority": "Clear",
                "tone": "ok",
                "severity": "none",
                "title": "No action items detected",
                "count": 0,
                "items": [],
                "detail": "Every automated support check passed for this scan.",
            }
        )
    return recommendations


def _charts(
    snapshot: Snapshot,
    wired_clients: int,
    wireless_clients: int,
    firmware_updates: int,
) -> list[dict]:
    charts: list[dict] = []
    total_devices = len(snapshot.devices)
    online_devices = sum(1 for device in snapshot.devices if device.online)
    if total_devices:
        charts.append(
            {
                "id": "fleet",
                "title": "Device fleet",
                "caption": f"{online_devices} of {total_devices} devices online",
                "type": "donut",
                "center_value": f"{online_devices / total_devices * 100:.0f}%",
                "center_label": "online",
                "segments": [
                    {"label": "Online", "value": online_devices, "tone": "ok"},
                    {
                        "label": "Offline",
                        "value": total_devices - online_devices,
                        "tone": "error",
                    },
                ],
            }
        )
    total_clients = wired_clients + wireless_clients
    if total_clients:
        charts.append(
            {
                "id": "clients",
                "title": "Client mix",
                "caption": f"{total_clients} connected clients",
                "type": "donut",
                "center_value": str(total_clients),
                "center_label": "clients",
                "segments": [
                    {"label": "Wired", "value": wired_clients, "tone": "accent"},
                    {"label": "Wi-Fi", "value": wireless_clients, "tone": "ok"},
                ],
            }
        )
    if total_devices:
        charts.append(
            {
                "id": "firmware",
                "title": "Firmware status",
                "caption": (
                    f"{_plural(firmware_updates, 'update')} available"
                    if firmware_updates
                    else "All devices are current"
                ),
                "type": "donut",
                "center_value": str(firmware_updates),
                "center_label": "updates",
                "segments": [
                    {
                        "label": "Current",
                        "value": total_devices - firmware_updates,
                        "tone": "ok",
                    },
                    {
                        "label": "Update available",
                        "value": firmware_updates,
                        "tone": "warn",
                    },
                ],
            }
        )
    poe_devices = [device for device in snapshot.devices if device.poe_budget]
    if poe_devices:
        rows = []
        for device in sorted(
            poe_devices,
            key=lambda item: _device_poe_used(item) / item.poe_budget,
            reverse=True,
        )[:6]:
            used = _device_poe_used(device)
            percent = used / device.poe_budget * 100
            rows.append(
                {
                    "label": device.name or device.mac,
                    "percent": min(100, round(percent)),
                    "display": f"{used:.1f} / {device.poe_budget:.0f} W",
                    "tone": "error" if percent > 100 else ("warn" if percent >= 90 else "accent"),
                }
            )
        used_total = sum(_device_poe_used(device) for device in poe_devices)
        budget_total = sum(device.poe_budget for device in poe_devices)
        charts.append(
            {
                "id": "poe",
                "title": "PoE budget",
                "caption": f"{used_total:.1f} W of {budget_total:.0f} W used",
                "type": "bars",
                "rows": rows,
            }
        )
    return charts


def _executive_summary(
    snapshot: Snapshot,
    score: dict,
    wired_clients: int,
    wireless_clients: int,
    firmware_updates: int,
) -> list[str]:
    site = snapshot.site_name or snapshot.site or "This site"
    total_devices = len(snapshot.devices)
    online_devices = sum(1 for device in snapshot.devices if device.online)
    paragraphs = [
        (
            f"{site} has {_plural(total_devices, 'adopted device')} "
            f"({online_devices} online) and {_plural(len(snapshot.clients), 'connected client')} "
            f"across {_plural(len(snapshot.networks), 'network')} and "
            f"{_plural(len(snapshot.wlans), 'SSID')}."
        ),
        f"{score['headline']}. {score['detail'].rstrip('.')}.",
    ]
    if firmware_updates:
        paragraphs.append(
            f"{_plural(firmware_updates, 'device')} can be updated. "
            f"Connectivity is {wired_clients} wired and {wireless_clients} Wi-Fi."
        )
    else:
        paragraphs.append(
            "All devices are on current firmware. "
            f"Connectivity is {wired_clients} wired and {wireless_clients} Wi-Fi."
        )
    return paragraphs


def _toc(
    sections: list[dict], *, has_charts: bool = True, has_recommendations: bool = True
) -> list[dict]:
    entries = [
        {"id": "executive", "title": "Executive summary", "count": None},
        {"id": "metrics", "title": "Site at a glance", "count": None},
    ]
    if has_charts:
        entries.append({"id": "charts", "title": "Fleet health", "count": None})
    if has_recommendations:
        entries.append({"id": "recommendations", "title": "Recommendations", "count": None})
    for section in sections:
        entries.append(
            {
                "id": section["id"],
                "title": section["title"],
                "count": len(section["rows"]),
            }
        )
    return entries


def logo_src(value: str, max_bytes: int = 2 * 1024 * 1024) -> str:
    """Turn a path or URL into something the report can embed.

    Local files become data URIs so the HTML report stays self-contained. URLs
    are passed through; if the file is missing or unsupported the report simply
    renders without a logo.
    """
    text = (value or "").strip()
    if not text:
        return ""
    if text.startswith("data:"):
        return text
    if text.startswith(("http://", "https://")):
        return text
    path = Path(text)
    if not path.is_file():
        return ""
    try:
        if path.stat().st_size > max_bytes:
            return ""
        payload = path.read_bytes()
    except OSError:
        return ""
    mime = {
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }.get(path.suffix.lower())
    if not mime:
        return ""
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def build_report(snapshot: Snapshot, branding: dict[str, Any] | None = None) -> dict:
    branding = branding or {}
    company = str(branding.get("company") or "").strip()
    prepared_by = str(branding.get("prepared_by") or "").strip()
    logo = str(branding.get("logo") or "").strip()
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

    findings = _findings(snapshot)
    score = _score(findings)
    check_rows = _support_checks(findings)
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
                _ports_label(device),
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
        key=lambda item: (not item.wired, (item.display_name or item.ip or item.mac).lower()),
    ):
        network = _network_for(client, net_by_id, net_by_vlan)
        client_rows.append(
            [
                client.display_name or client.mac,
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
        "title": "Site handover report",
        "scope": "Whole site · diagram filters do not apply",
        "company": company,
        "prepared_by": prepared_by,
    }

    charts = _charts(snapshot, wired_clients, wireless_clients, firmware_updates)
    recommendations = _recommendations(findings)
    cover = {
        "eyebrow": f"{company} · UniMapper site report" if company else "UniMapper · site report",
        "title": "Site handover report",
        "site": meta["site"],
        "subtitle": (
            f"{_plural(total_devices, 'device')} · "
            f"{_plural(len(snapshot.clients), 'client')} · "
            f"{_plural(len(snapshot.networks), 'network')}"
        ),
        "generated": _stamp(meta["generated_at"]),
        "controller": meta["controller"],
        "mode": meta["mode"],
        "version": meta["version"],
        "scope": meta["scope"],
        "company": company,
        "prepared_by": prepared_by,
        "logo": logo,
        "confidential": (
            "Confidential: this document contains network configuration and "
            "client information. Share only with authorised recipients."
        ),
    }

    report_data = {
        "meta": meta,
        "cover": cover,
        "branding": {"company": company, "prepared_by": prepared_by, "logo": logo},
        "score": score,
        "executive_summary": _executive_summary(
            snapshot, score, wired_clients, wireless_clients, firmware_updates
        ),
        "summary": summary,
        "charts": charts,
        "recommendations": recommendations,
        "toc": _toc(
            sections,
            has_charts=bool(charts),
            has_recommendations=bool(recommendations),
        ),
        "sections": sections,
        "warnings": list(snapshot.warnings),
    }
    return report_data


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
    cover = report.get("cover", {})
    score = report.get("score", {})
    lines = [
        f"# {cover.get('site') or meta['site']} — Site handover report",
        "",
        f"> {cover.get('confidential', '')}",
        "",
        f"- **Generated:** {cover.get('generated') or meta['generated_at']}",
        f"- **Controller:** {meta['controller'] or '—'}",
        f"- **Mode:** {meta['mode'] or '—'}",
        f"- **Scope:** {meta.get('scope') or 'Whole site'}",
        f"- **UniMapper:** {meta['version']}",
    ]
    if meta.get("company"):
        lines.append(f"- **Company:** {meta['company']}")
    if meta.get("prepared_by"):
        lines.append(f"- **Prepared by:** {meta['prepared_by']}")
    lines += [
        "",
        f"## Assessment — {score.get('value', '—')}/100 ({score.get('grade', '—')})",
        "",
        f"**{score.get('headline', '')}.** {score.get('detail', '')}",
        "",
    ]
    for paragraph in report.get("executive_summary", []):
        lines.append(paragraph)
        lines.append("")
    lines.append("## Site at a glance")
    lines.append("")
    for item in report["summary"]:
        lines.append(f"- **{item['label']}:** {item['value']} ({item['hint']})")
    lines.append("")
    recommendations = report.get("recommendations") or []
    if recommendations:
        lines.append("## Recommendations")
        lines.append("")
        for item in recommendations:
            lines.append(f"### {item['priority']} · {item['title']}")
            lines.append("")
            lines.append(item["detail"])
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
    lines.append(
        "_Verify configuration changes against the controller before relying on this report._"
    )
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


def _html_chart(chart: dict) -> str:
    if chart.get("type") == "donut":
        segments = [segment for segment in chart["segments"] if segment.get("value")]
        total = sum(segment["value"] for segment in segments) or 1
        circumference = 2 * math.pi * 46
        offset = 0.0
        circles = ['<circle class="track" cx="60" cy="60" r="46" fill="none" stroke-width="13"/>']
        for segment in segments:
            length = circumference * segment["value"] / total
            dash_offset = -offset
            circles.append(
                '<circle class="seg {tone}" cx="60" cy="60" r="46" fill="none" '
                'stroke-width="13" stroke-dasharray="{length:.2f} {rest:.2f}" '
                'stroke-dashoffset="{dash_offset:.2f}" transform="rotate(-90 60 60)"/>'.format(
                    tone=_e(segment.get("tone") or "accent"),
                    length=length,
                    rest=circumference - length,
                    dash_offset=dash_offset,
                )
            )
            offset += length
        svg = (
            '<svg class="report-donut" viewBox="0 0 120 120" role="img" aria-label="{caption}">'
            "{circles}"
            '<text class="donut-value" x="60" y="59" text-anchor="middle">{value}</text>'
            '<text class="donut-label" x="60" y="74" text-anchor="middle">{label}</text>'
            "</svg>"
        ).format(
            caption=_e(chart.get("caption", "")),
            circles="".join(circles),
            value=_e(chart.get("center_value", "")),
            label=_e(chart.get("center_label", "")),
        )
        legend = "".join(
            '<span class="legend-item"><i class="dot {tone}"></i>{label} '
            "<b>{value}</b></span>".format(
                tone=_e(segment.get("tone") or "accent"),
                label=_e(segment.get("label")),
                value=_e(segment.get("value")),
            )
            for segment in chart["segments"]
        )
        body = f'<div class="chart-body"><div>{svg}</div><div class="chart-legend">{legend}</div></div>'
    else:
        rows = "".join(
            '<div class="report-bar-row">'
            '<span class="report-bar-label">{label}</span>'
            '<span class="report-bar-track"><i class="{tone}" style="width:{width}%"></i></span>'
            '<span class="report-bar-value">{display}</span>'
            "</div>".format(
                label=_e(row.get("label")),
                tone=_e(row.get("tone") or "accent"),
                width=max(0, min(100, int(row.get("percent") or 0))),
                display=_e(row.get("display")),
            )
            for row in chart.get("rows", [])
        )
        body = f'<div class="report-bars">{rows}</div>'
    return (
        '<article class="chart-card">'
        f'<h3>{_e(chart.get("title"))}</h3>'
        f'<p class="chart-caption">{_e(chart.get("caption"))}</p>'
        f"{body}"
        "</article>"
    )


def to_html(report: dict, nonce: str = "") -> str:
    meta = report["meta"]
    cover = report.get("cover", {})
    score = report.get("score", {})
    style_nonce = f' nonce="{_e(nonce)}"' if nonce else ""
    branding = report.get("branding", {})
    company = str(branding.get("company") or "").strip()
    prepared_by = str(branding.get("prepared_by") or "").strip()
    logo = str(branding.get("logo") or "").strip()
    logo_html = (
        f'<img class="cover-logo" src="{_e(logo)}" alt="">' if logo else ""
    )
    prepared_html = (
        f"<div><dt>Prepared by</dt><dd>{_e(prepared_by)}</dd></div>"
        if prepared_by
        else ""
    )
    footer_brand = " · ".join(
        part for part in (company, prepared_by and f"Prepared by {prepared_by}") if part
    )
    title = f"{cover.get('site') or meta['site']} — Site handover report"
    summary = "".join(
        '<div class="tile">'
        f'<span class="tile-label">{_e(item["label"])}</span>'
        f'<strong>{_e(item["value"])}</strong>'
        f'<span class="tile-hint">{_e(item["hint"])}</span>'
        "</div>"
        for item in report["summary"]
    )
    charts = "".join(_html_chart(chart) for chart in report.get("charts", []))
    recommendations = "".join(
        '<article class="recommendation {tone}">'
        '<div class="recommendation-head">'
        '<span class="badge {tone}">{priority}</span>'
        "<h3>{title}</h3>"
        '<span class="recommendation-count">{count}</span>'
        "</div>"
        '<p class="recommendation-detail">{detail}</p>'
        "</article>".format(
            tone=_e(item.get("tone") or "ok"),
            priority=_e(item.get("priority")),
            title=_e(item.get("title")),
            count=_e(f"{item.get('count')} item{'s' if item.get('count') != 1 else ''}"),
            detail=_e(item.get("detail")),
        )
        for item in report.get("recommendations", [])
    )
    toc = "".join(
        f'<a href="#section-{_e(entry["id"])}">{_e(entry["title"])}</a>'
        for entry in report.get("toc", [])
    )
    paragraphs = "".join(
        f"<p>{_e(paragraph)}</p>" for paragraph in report.get("executive_summary", [])
    )
    sections = "".join(
        f'<section id="section-{_e(section["id"])}">'
        '<div class="section-head">'
        f"<h2>{_e(section['title'])}</h2>"
        f'<span class="section-count">{len(section["rows"])} rows</span>'
        "</div>"
        f"<p class=\"note\">{_e(section['note'])}</p>"
        f"{_html_table(section['headers'], section['rows'])}"
        "</section>"
        for section in report["sections"]
    )
    warnings = ""
    if report["warnings"]:
        items = "".join(f"<li>{_e(warning)}</li>" for warning in report["warnings"])
        warnings = (
            '<section id="section-warnings"><h2>Report warnings</h2>'
            f"<ul>{items}</ul></section>"
        )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(title)}</title>
<style{style_nonce}>
  :root {{ color-scheme: light; --accent: #0b5fff; --ink: #0f172a; --muted: #64748b;
          --line: #e2e8f0; --ok: #16a34a; --warn: #d97706; --error: #dc2626; }}
  @page {{ size: A4 landscape; margin: 12mm; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 28px; background: #eef2f7; color: var(--ink);
         font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
         line-height: 1.5; }}
  .page {{ max-width: 1180px; margin: 0 auto; background: #fff; border: 1px solid #dbe3ee;
          border-radius: 18px; padding: 30px 34px 40px; box-shadow: 0 18px 50px rgba(15,23,42,.1); }}
  .cover {{ position: relative; overflow: hidden; border-radius: 16px; padding: 46px 48px 38px;
           color: #fff; background: radial-gradient(circle at 90% 10%, rgba(96,165,250,.55), transparent 38%),
                       linear-gradient(135deg, #081a3a 0%, #0b3f9e 58%, #0b5fff 100%); }}
  .cover-eyebrow {{ display: inline-block; padding: 5px 10px; border: 1px solid rgba(255,255,255,.38);
                   border-radius: 999px; font-size: 10px; font-weight: 800; letter-spacing: .14em;
                   text-transform: uppercase; }}
  .cover-logo {{ display: block; max-height: 34px; max-width: 190px; margin-bottom: 14px;
                object-fit: contain; }}
  .cover h1 {{ margin: 22px 0 2px; font-size: 46px; line-height: 1.05; letter-spacing: -.035em; }}
  .cover-title {{ margin: 0; font-size: 19px; font-weight: 600; color: #dbeafe; }}
  .cover-subtitle {{ margin: 6px 0 26px; color: #bfdbfe; font-size: 13px; }}
  .cover-meta {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px;
                margin: 0; padding: 18px 0 0; border-top: 1px solid rgba(255,255,255,.28); }}
  .cover-meta div {{ min-width: 0; }}
  .cover-meta dt {{ margin: 0 0 3px; color: #93c5fd; font-size: 9.5px; font-weight: 800;
                   letter-spacing: .1em; text-transform: uppercase; }}
  .cover-meta dd {{ margin: 0; font-size: 12px; overflow-wrap: anywhere; }}
  .cover-confidential {{ margin: 22px 0 0; padding-top: 14px; border-top: 1px solid rgba(255,255,255,.28);
                        color: #bfdbfe; font-size: 10.5px; }}
  .toc {{ display: flex; flex-wrap: wrap; gap: 7px; align-items: center; margin: 20px 0 4px;
         padding: 10px 12px; border: 1px solid var(--line); border-radius: 12px; background: #f8fafc; }}
  .toc-label {{ margin-right: 4px; color: var(--muted); font-size: 9.5px; font-weight: 800;
               letter-spacing: .1em; text-transform: uppercase; }}
  .toc a {{ padding: 4px 8px; border-radius: 7px; color: #1d4ed8; background: #eff6ff;
           font-size: 11px; font-weight: 600; text-decoration: none; }}
  .assessment {{ display: grid; grid-template-columns: 280px 1fr; gap: 18px; margin-top: 26px;
                align-items: stretch; }}
  .score-card {{ display: flex; align-items: center; gap: 15px; padding: 18px;
                border: 1px solid var(--line); border-radius: 14px; background: #f8fafc; }}
  .score-value {{ font-size: 46px; font-weight: 800; line-height: 1; letter-spacing: -.05em; }}
  .score-scale {{ margin-left: 4px; color: var(--muted); font-size: 11px; font-weight: 700; }}
  .score-copy h2 {{ margin: 7px 0 4px; font-size: 17px; }}
  .score-copy p {{ margin: 0; color: var(--muted); font-size: 11.5px; }}
  .executive p {{ margin: 0 0 7px; font-size: 12.5px; }}
  h2 {{ margin: 0 0 4px; font-size: 17px; letter-spacing: -.01em; }}
  .note {{ margin: 0 0 10px; color: var(--muted); font-size: 11.5px; }}
  .summary {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(125px, 1fr));
             gap: 10px; margin-top: 22px; }}
  .tile {{ border: 1px solid var(--line); border-radius: 11px; padding: 11px 12px; background: #f8fafc; }}
  .tile-label {{ display: block; color: var(--muted); font-size: 9.5px; font-weight: 800;
                letter-spacing: .08em; text-transform: uppercase; }}
  .tile strong {{ display: block; font-size: 21px; margin: 3px 0 1px; letter-spacing: -.02em; }}
  .tile-hint {{ display: block; color: var(--muted); font-size: 10.5px; }}
  .chart-grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px; margin-top: 24px; }}
  .chart-card {{ border: 1px solid var(--line); border-radius: 13px; padding: 15px 16px;
                background: #fff; break-inside: avoid; }}
  .chart-card h3 {{ margin: 0; font-size: 13px; }}
  .chart-caption {{ margin: 2px 0 10px; color: var(--muted); font-size: 10.5px; }}
  .chart-body {{ display: flex; align-items: center; gap: 20px; }}
  .report-donut {{ width: 124px; height: 124px; flex: none; }}
  .report-donut .track {{ stroke: #e2e8f0; }}
  .report-donut .seg.ok {{ stroke: #16a34a; }}
  .report-donut .seg.warn {{ stroke: #d97706; }}
  .report-donut .seg.error {{ stroke: #dc2626; }}
  .report-donut .seg.accent {{ stroke: #0b5fff; }}
  .donut-value {{ fill: #0f172a; font-size: 21px; font-weight: 800; letter-spacing: -.04em; }}
  .donut-label {{ fill: #64748b; font-size: 9px; font-weight: 700; text-transform: uppercase;
                 letter-spacing: .08em; }}
  .chart-legend {{ display: grid; gap: 7px; font-size: 11px; }}
  .legend-item {{ display: flex; align-items: center; gap: 6px; }}
  .legend-item b {{ margin-left: auto; font-size: 12px; }}
  .dot {{ width: 9px; height: 9px; border-radius: 50%; display: inline-block; background: #0b5fff; }}
  .dot.ok {{ background: #16a34a; }} .dot.warn {{ background: #d97706; }}
  .dot.error {{ background: #dc2626; }} .dot.accent {{ background: #0b5fff; }}
  .report-bars {{ display: grid; gap: 10px; margin-top: 4px; }}
  .report-bar-row {{ display: grid; grid-template-columns: 112px 1fr auto; gap: 9px; align-items: center;
                    font-size: 10.5px; }}
  .report-bar-label {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .report-bar-track {{ height: 9px; border-radius: 999px; background: #e2e8f0; overflow: hidden; }}
  .report-bar-track i {{ display: block; height: 100%; border-radius: inherit; background: #0b5fff; }}
  .report-bar-track i.ok {{ background: #16a34a; }} .report-bar-track i.warn {{ background: #d97706; }}
  .report-bar-track i.error {{ background: #dc2626; }}
  .report-bar-value {{ color: var(--muted); font-size: 10px; white-space: nowrap; }}
  .recommendations {{ display: grid; gap: 10px; margin-top: 24px; }}
  .recommendation {{ border: 1px solid var(--line); border-left: 4px solid #0b5fff;
                    border-radius: 11px; padding: 13px 15px; background: #f8fafc; break-inside: avoid; }}
  .recommendation.high {{ border-left-color: #dc2626; }}
  .recommendation.medium {{ border-left-color: #d97706; }}
  .recommendation.low {{ border-left-color: #0b5fff; }}
  .recommendation.ok {{ border-left-color: #16a34a; }}
  .recommendation-head {{ display: flex; align-items: center; gap: 9px; }}
  .recommendation-head h3 {{ margin: 0; font-size: 13px; }}
  .recommendation-count {{ margin-left: auto; color: var(--muted); font-size: 10.5px; font-weight: 700; }}
  .recommendation-detail {{ margin: 5px 0 0; color: #334155; font-size: 11.5px; }}
  .badge {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 9.5px;
           font-weight: 800; text-transform: uppercase; letter-spacing: .04em; background: #e2e8f0; color: #334155; }}
  .badge.ok {{ background: #dcfce7; color: #166534; }} .badge.warn {{ background: #fef3c7; color: #92400e; }}
  .badge.error, .badge.high {{ background: #fee2e2; color: #991b1b; }}
  .badge.medium {{ background: #fef3c7; color: #92400e; }} .badge.low {{ background: #dbeafe; color: #1e40af; }}
  section {{ margin-top: 26px; }}
  .section-head {{ display: flex; align-items: baseline; justify-content: space-between; gap: 12px;
                  border-bottom: 1px solid var(--line); padding-bottom: 5px; margin-bottom: 7px; }}
  .section-count {{ color: var(--muted); font-size: 10px; font-weight: 700; }}
  .table-wrap {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 10.5px; }}
  th {{ text-align: left; color: #475569; background: #f1f5f9; font-size: 9px;
       letter-spacing: .04em; text-transform: uppercase; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 5px 7px; vertical-align: top; }}
  tbody tr:nth-child(even) {{ background: #f8fafc; }}
  tbody tr {{ break-inside: avoid; }}
  .empty {{ color: var(--muted); font-size: 12px; font-style: italic; }}
  .warnings ul {{ margin: 0; padding-left: 18px; color: #92400e; font-size: 11.5px; }}
  footer {{ margin-top: 34px; padding-top: 12px; border-top: 1px solid var(--line);
           color: #94a3b8; font-size: 10px; display: flex; justify-content: space-between; gap: 16px; }}
  @media print {{
    body {{ padding: 0; background: #fff; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
    .page {{ border: 0; box-shadow: none; max-width: none; padding: 0; }}
    .cover {{ color: #0f172a; background: #fff; border-radius: 0; padding: 18mm 0 14mm;
             border-top: 6px solid #0b5fff; min-height: 170mm; display: flex; flex-direction: column;
             justify-content: center; page-break-after: always; }}
    .cover h1 {{ font-size: 40px; }}
    .cover-title, .cover-subtitle {{ color: #334155; }}
    .cover-eyebrow {{ color: #0b5fff; border-color: #bfdbfe; }}
    .cover-meta {{ border-top-color: #cbd5e1; }}
    .cover-meta dt, .cover-confidential {{ color: #64748b; }}
    .cover-confidential {{ border-top-color: #cbd5e1; }}
    .toc {{ display: none; }}
    .assessment {{ grid-template-columns: 230px 1fr; }}
    .summary {{ grid-template-columns: repeat(4, 1fr); }}
    .chart-grid {{ grid-template-columns: repeat(2, 1fr); }}
    .report-donut {{ width: 100px; height: 100px; }}
    .table-wrap {{ overflow: visible; }}
    table {{ font-size: 8.5px; }}
    th, td {{ padding: 4px 5px; white-space: normal; }}
    thead {{ display: table-header-group; }}
    section {{ break-inside: auto; }}
    h2, .chart-card, .recommendation, .tile {{ break-inside: avoid; }}
  }}
</style>
</head>
<body>
<div class="page">
  <header class="cover">
    {logo_html}
    <span class="cover-eyebrow">{_e(cover.get('eyebrow'))}</span>
    <h1>{_e(cover.get('site') or meta['site'])}</h1>
    <p class="cover-title">{_e(cover.get('title', 'Site handover report'))}</p>
    <p class="cover-subtitle">{_e(cover.get('subtitle'))}</p>
    <dl class="cover-meta">
      <div><dt>Generated</dt><dd>{_e(cover.get('generated'))}</dd></div>
      <div><dt>Controller</dt><dd>{_e(cover.get('controller'))}</dd></div>
      <div><dt>Mode</dt><dd>{_e(cover.get('mode'))}</dd></div>
      <div><dt>UniMapper</dt><dd>{_e(cover.get('version'))}</dd></div>
      {prepared_html}
    </dl>
    <p class="cover-confidential">{_e(cover.get('confidential'))}</p>
  </header>
  <nav class="toc" aria-label="Report contents">
    <span class="toc-label">In this report</span>
    {toc}
  </nav>
  <div class="assessment" id="section-executive">
    <div class="score-card">
      <div><div class="score-value">{_e(score.get('value'))}<span class="score-scale">/ 100</span></div></div>
      <div class="score-copy">
        <span class="badge {_e(score.get('tone'))}">{_e(score.get('grade'))}</span>
        <h2>{_e(score.get('headline'))}</h2>
        <p>{_e(score.get('detail'))}</p>
      </div>
    </div>
    <div class="executive">
      <h2>Executive summary</h2>
      {paragraphs}
      <p class="note">{_e(meta.get('scope'))}</p>
    </div>
  </div>
  <div class="summary" id="section-metrics">{summary}</div>
  <div class="chart-grid" id="section-charts">{charts}</div>
  <section id="section-recommendations">
    <h2>Recommendations</h2>
    <p class="note">Grouped findings, ordered by priority and frequency.</p>
    <div class="recommendations">{recommendations}</div>
  </section>
  {sections}
  {warnings}
  <footer>
    <span>{_e(footer_brand + ' · ' if footer_brand else '')}Generated by UniMapper {_e(meta['version'])} · {_e(meta['scope'])}</span>
    <span>Verify configuration changes against the controller before relying on this report.</span>
  </footer>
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

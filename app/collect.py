"""Normalise raw UniFi payloads into the typed Snapshot model."""

from __future__ import annotations

import re
from datetime import timezone
from ipaddress import ip_network
from typing import Any, Iterable, Optional

from app import catalog
from app.models import (
    Client,
    Device,
    FirewallRule,
    HealthItem,
    LldpNeighbor,
    Network,
    Port,
    Snapshot,
    Uplink,
    Wlan,
    utcnow,
)

_MAC_RE = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$", re.IGNORECASE)


def as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_dbm(value: Any) -> Optional[int]:
    """Signal strength is <= 0 dBm; some firmware reports the magnitude."""
    number = as_int(value, 0)
    if not number:
        return None
    return -abs(number)


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_optional_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


_STP_NAMES = {
    "0": "disabled",
    "1": "blocking",
    "2": "listening",
    "3": "learning",
    "4": "forwarding",
    "9": "unknown",
}


def _stp_state(value: Any) -> str:
    text = str(value or "").strip().lower()
    return _STP_NAMES.get(text, text)


def _int_values(value: Any) -> list[int]:
    """Parse VLAN/port lists that arrive as arrays, comma strings or scalars."""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        items: Iterable[Any] = value
    else:
        text = str(value).strip().strip("[]()")
        items = re.split(r"[,\s]+", text)
    out: list[int] = []
    for item in items:
        number = as_int(item, -1)
        if 0 < number <= 4094 and number not in out:
            out.append(number)
    return out


def _tagged_vlans(port: dict, net_by_id: dict[str, Network]) -> list[int]:
    out: list[int] = []
    for net_id in port.get("tagged_networkconf_ids") or []:
        network = net_by_id.get(str(net_id))
        if network and network.vlan is not None and network.vlan not in out:
            out.append(network.vlan)
    for vlan in _int_values(
        port.get("tagged_vlans") or port.get("taggedVlans") or port.get("tagged_vlan")
    ):
        if vlan not in out:
            out.append(vlan)
    return sorted(out)


def _port_disabled(port: dict) -> bool:
    return (
        as_bool(port.get("disabled"))
        or port.get("enable") is False
        or str(port.get("admin_state") or "").strip().lower() == "disabled"
    )


def _lag_members(raw: dict) -> dict[int, str]:
    """Map port indexes to a LAG name using either shape UniFi exposes.

    Controllers report aggregates as either a lead port with
    `op_mode=aggregate` + `aggregate_members`, or as a `lags` list. Supporting
    both keeps the diagram useful across Network versions.
    """
    out: dict[int, str] = {}
    lags = raw.get("lags") or raw.get("lag_groups") or []
    if isinstance(lags, dict):
        lags = list(lags.values())
    for index, lag in enumerate(lags or [], start=1):
        if not isinstance(lag, dict):
            continue
        name = str(
            lag.get("name") or lag.get("lag_name") or lag.get("id") or f"LAG-{index}"
        )
        members = (
            lag.get("members")
            or lag.get("ports")
            or lag.get("port_idxs")
            or lag.get("aggregate_members")
            or []
        )
        for item in members:
            idx = as_int(item.get("port_idx") if isinstance(item, dict) else item)
            if idx:
                out[idx] = name

    interfaces = raw.get("port_table") or raw.get("interfaces") or raw.get("ports") or []
    if isinstance(interfaces, dict):
        interfaces = list(interfaces.values())
    for port in interfaces or []:
        if not isinstance(port, dict):
            continue
        lead = as_int(port.get("port_idx") or port.get("idx"))
        if not lead:
            continue
        members = [lead] + _int_values(
            port.get("aggregate_members") or port.get("aggregateMembers")
        )
        op_mode = str(port.get("op_mode") or port.get("opMode") or "").strip().lower()
        if op_mode != "aggregate" and len(members) < 2:
            continue
        name = str(
            port.get("lag_name")
            or port.get("lag_id")
            or port.get("lag")
            or f"LAG-{lead}"
        )
        for idx in members:
            out.setdefault(idx, name)
    return out


def _port_lag(port: dict, lag_members: dict[int, str]) -> str:
    idx = as_int(port.get("port_idx") or port.get("idx"))
    name = lag_members.get(idx, "")
    if name:
        return name
    direct = port.get("lag_name") or port.get("lag_id") or port.get("lag")
    if direct:
        return str(direct)
    aggregated = port.get("aggregated_by")
    if isinstance(aggregated, (int, str)) and str(aggregated).strip() not in (
        "",
        "0",
        "false",
        "False",
    ):
        text = str(aggregated)
        return f"LAG-{text}" if text.isdigit() else text
    return ""


def portconf_names_from_legacy(raw: Iterable[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        profile_id = str(item.get("_id") or item.get("id") or "")
        name = str(item.get("name") or item.get("description") or "").strip()
        if profile_id and name:
            out[profile_id] = name
    return out


def _device_temperature(raw: dict) -> Optional[float]:
    values: list[float] = []
    for item in raw.get("temperatures") or []:
        value = item.get("value", item.get("temperature")) if isinstance(item, dict) else item
        number = as_optional_float(value)
        if number is not None:
            values.append(number)
    if values:
        return max(values)
    for key in ("general_temperature", "temperature", "temp"):
        number = as_optional_float(raw.get(key))
        if number is not None:
            return number
    return None


def _device_metrics(raw: dict) -> tuple[Optional[float], Optional[float], Optional[float]]:
    stats = raw.get("system-stats") or raw.get("system_stats") or raw.get("sysStats") or {}
    if not isinstance(stats, dict):
        stats = {}
    cpu = as_optional_float(stats.get("cpu"))
    if cpu is None:
        cpu = as_optional_float(raw.get("cpuUtilizationPct") or raw.get("cpu"))
    memory = as_optional_float(stats.get("mem"))
    if memory is None:
        memory = as_optional_float(raw.get("memoryUtilizationPct") or raw.get("memory"))
    return cpu, memory, _device_temperature(raw)


def _firmware_fields(raw: dict) -> tuple[str, str, bool]:
    version = str(
        raw.get("version") or raw.get("firmware") or raw.get("firmwareVersion") or ""
    )
    latest = str(
        raw.get("upgrade_to_firmware")
        or raw.get("upgradeToFirmware")
        or raw.get("latestFirmwareVersion")
        or raw.get("availableFirmwareVersion")
        or ""
    )
    upgradeable = (
        as_bool(raw.get("upgradable"))
        or as_bool(raw.get("upgradeable"))
        or as_bool(raw.get("firmwareUpdatable"))
    )
    return version, latest, upgradeable or bool(latest and version and latest != version)


def _poe_fields(raw: dict, ports: list[Port]) -> tuple[float, float]:
    budget = as_float(
        raw.get("total_max_effective_power")
        or raw.get("total_max_power")
        or raw.get("poeBudget")
    )
    used = as_float(raw.get("total_used_power") or raw.get("poeUsed"))
    if not used:
        used = sum(port.poe_power for port in ports if port.poe_power > 0)
    return budget, used


def mbps(value: Any) -> int:
    """Accept 1000, '1000', '1G', '1 Gbps', '10Gbps'."""
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip().lower()
    if not text:
        return 0
    try:
        if text.endswith("gbps") or text.endswith("g"):
            return int(float(text.rstrip("gbps").strip() or 0) * 1000)
        if text.endswith("mbps") or text.endswith("m"):
            return int(float(text.rstrip("mbps").strip() or 0))
        return int(float(text))
    except ValueError:
        return 0


def looks_like_mac(value: str) -> bool:
    return bool(_MAC_RE.match((value or "").strip()))


def _media(port: dict) -> str:
    media = str(port.get("media") or "").upper()
    if media:
        return media
    return "SFP+" if as_int(port.get("speed")) >= 10000 else "GE"


def _network_subnet(item: dict) -> str:
    subnet = str(item.get("ip_subnet") or item.get("subnet") or "").strip()
    if subnet:
        if "/" in subnet:
            try:
                return str(ip_network(subnet, strict=False))
            except ValueError:
                return subnet
        return subnet
    address = str(item.get("wan_ip") or "").strip()
    netmask = str(item.get("wan_netmask") or "").strip()
    if address and netmask:
        try:
            return str(ip_network(f"{address}/{netmask}", strict=False))
        except ValueError:
            return ""
    return ""


def _gateway_from_subnet(subnet: str) -> str:
    try:
        network = ip_network(subnet, strict=False)
    except ValueError:
        return ""
    if network.num_addresses < 4:
        return ""
    return str(network.network_address + 1)


def _network_dns(item: dict) -> list[str]:
    purpose = str(item.get("purpose") or "").lower()
    enabled = item.get("dhcpd_dns_enabled")
    use_dhcp_dns = True if enabled is None else as_bool(enabled)
    keys: list[str] = []
    if use_dhcp_dns:
        keys = [f"dhcpd_dns_{idx}" for idx in range(1, 5)]
    if purpose == "wan" or not keys:
        keys += [f"wan_dns{idx}" for idx in range(1, 5)]
        keys += [f"wan_dns_{idx}" for idx in range(1, 5)]
    out: list[str] = []
    for key in keys:
        value = str(item.get(key) or "").strip()
        if value and value not in out:
            out.append(value)
    return out


def networks_from_legacy(raw: Iterable[dict]) -> list[Network]:
    out: list[Network] = []
    for item in raw or []:
        purpose = str(item.get("purpose") or "")
        subnet = _network_subnet(item)
        gateway = str(
            item.get("gateway")
            or item.get("dhcpd_gateway")
            or item.get("wan_gateway")
            or ""
        ).strip() or _gateway_from_subnet(subnet)
        out.append(
            Network(
                id=str(item.get("_id") or item.get("id") or ""),
                name=str(item.get("name") or "Network"),
                vlan=as_int(item.get("vlan"), 0) or None,
                purpose=purpose,
                subnet=subnet,
                enabled=as_bool(item.get("enabled", True)),
                gateway=gateway,
                dhcp_enabled=as_bool(item.get("dhcpd_enabled")),
                dhcp_start=str(item.get("dhcpd_start") or ""),
                dhcp_stop=str(item.get("dhcpd_stop") or ""),
                dns=_network_dns(item),
                domain=str(item.get("domain_name") or ""),
            )
        )
    return out


def _wlan_security(item: dict) -> str:
    security = str(item.get("security") or "").strip().lower()
    wpa_mode = str(item.get("wpa_mode") or "").strip().lower()
    if security in ("", "open", "none") and not wpa_mode:
        return "Open"
    text = f"{security} {wpa_mode}"
    if (
        "enterprise" in text
        or "8021x" in text
        or "eap" in text
        or item.get("radiusprofile_id")
    ):
        return "WPA-Enterprise"
    if "wpa3" in text or as_bool(item.get("wpa3_support")):
        return "WPA3"
    if "wpa2" in text:
        return "WPA2"
    if "wep" in text:
        return "WEP"
    if "wpa" in text:
        return "WPA"
    return str(item.get("security") or wpa_mode or "Unknown")


def _wlan_band(item: dict) -> str:
    raw = str(item.get("wlan_band") or item.get("band") or "").strip().lower()
    compact = raw.replace(" ", "").replace("ghz", "g")
    if compact in ("both", "all"):
        return "2.4 + 5 GHz"
    bands = []
    if "2" in compact:
        bands.append("2.4")
    if "5" in compact:
        bands.append("5")
    if "6" in compact:
        bands.append("6")
    if len(bands) > 1:
        return " + ".join(bands) + " GHz"
    if bands:
        return bands[0] + " GHz"
    return raw


def _wlan_mac_filter(item: dict) -> str:
    if not as_bool(item.get("mac_filter_enabled")):
        return ""
    policy = str(item.get("mac_filter_policy") or "").strip().lower()
    return "Allow list" if policy == "allow" else "Deny list"


def wlans_from_legacy(raw: Iterable[dict], net_by_id: dict[str, Network]) -> list[Wlan]:
    out: list[Wlan] = []
    for item in raw or []:
        net_id = str(item.get("networkconf_id") or "")
        network = net_by_id.get(net_id)
        out.append(
            Wlan(
                id=str(item.get("_id") or item.get("id") or ""),
                name=str(item.get("name") or "SSID"),
                enabled=as_bool(item.get("enabled", True)),
                security=_wlan_security(item),
                network_id=net_id,
                vlan=network.vlan if network else None,
                band=_wlan_band(item),
                guest=as_bool(item.get("is_guest")),
                hidden=as_bool(item.get("hide_ssid")),
                mac_filter=_wlan_mac_filter(item),
            )
        )
    out.sort(key=lambda wlan: (not wlan.enabled, wlan.name.lower()))
    return out


_RULESET_LABELS = {
    "WAN_IN": "WAN in",
    "WAN_OUT": "WAN out",
    "WAN_LOCAL": "WAN local",
    "LAN_IN": "LAN in",
    "LAN_OUT": "LAN out",
    "LAN_LOCAL": "LAN local",
    "GUEST_IN": "Guest in",
    "GUEST_OUT": "Guest out",
    "GUEST_LOCAL": "Guest local",
}


def _action_label(value: Any) -> str:
    return {
        "accept": "Allow",
        "allow": "Allow",
        "drop": "Block",
        "block": "Block",
        "reject": "Reject",
    }.get(str(value or "").strip().lower(), str(value or "").title() or "—")


def _protocol_label(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(item) for item in value if item)
    text = str(value or "").strip()
    if not text:
        return "All"
    return {
        "all": "All",
        "tcp_udp": "TCP/UDP",
        "tcpudp": "TCP/UDP",
    }.get(text.lower(), text.upper())


def _rule_side(address: Any, group_ids: Any, group_names: dict[str, str]) -> str:
    bits: list[str] = []
    text = str(address or "").strip()
    if text and text.lower() not in ("any", "any4", "any6"):
        bits.append(text)
    if isinstance(group_ids, (list, tuple, set)):
        for group_id in group_ids:
            name = group_names.get(str(group_id))
            if name and name not in bits:
                bits.append(name)
    return ", ".join(bits) or "Any"


def _rule_ports(item: dict) -> str:
    bits = []
    for label, key in (("src", "src_port"), ("dst", "dst_port")):
        value = str(item.get(key) or "").strip()
        if value and value.lower() not in ("any", ""):
            bits.append(f"{label} {value}")
    return " · ".join(bits)


def firewall_groups_from_legacy(raw: Iterable[dict]) -> dict[str, str]:
    groups: dict[str, str] = {}
    for item in raw or []:
        group_id = str(item.get("_id") or item.get("id") or "")
        name = str(item.get("name") or "").strip()
        if group_id and name:
            groups[group_id] = name
    return groups


def firewall_rules_from_legacy(
    raw: Iterable[dict], group_names: dict[str, str] | None = None
) -> list[FirewallRule]:
    group_names = group_names or {}
    out: list[FirewallRule] = []
    for item in raw or []:
        ruleset = str(item.get("ruleset") or "")
        out.append(
            FirewallRule(
                id=str(item.get("_id") or item.get("id") or ""),
                name=str(item.get("name") or "Firewall rule"),
                enabled=as_bool(item.get("enabled", True)),
                action=_action_label(item.get("action")),
                ruleset=_RULESET_LABELS.get(ruleset, ruleset.replace("_", " ").title() or "Rule"),
                protocol=_protocol_label(item.get("protocol")),
                source=_rule_side(
                    item.get("src_address"), item.get("src_firewallgroup_ids"), group_names
                ),
                destination=_rule_side(
                    item.get("dst_address"), item.get("dst_firewallgroup_ids"), group_names
                ),
                port=_rule_ports(item),
                description=str(item.get("description") or item.get("comment") or ""),
                order=as_int(item.get("rule_index"), 0) or None,
            )
        )
    out.sort(key=lambda rule: (rule.ruleset, rule.order or 0, rule.name.lower()))
    return out


def firewall_zones_from_legacy(raw: Iterable[dict]) -> dict[str, str]:
    zones: dict[str, str] = {}
    for item in raw or []:
        zone_id = str(item.get("_id") or item.get("id") or "")
        name = str(item.get("name") or "").strip()
        if zone_id and name:
            zones[zone_id] = name
    return zones


def _zone_target(value: Any, zone_names: dict[str, str]) -> str:
    if isinstance(value, dict):
        zone_id = str(
            value.get("zone_id") or value.get("zoneId") or value.get("id") or ""
        )
        label = zone_names.get(zone_id, zone_id) or "Any"
        ips = value.get("ips") or value.get("ip_addresses") or []
        if isinstance(ips, str):
            ips = [ips]
        if ips:
            label += " " + ", ".join(str(ip) for ip in ips if ip)
        port = str(value.get("port") or value.get("ports") or "").strip()
        if port:
            label += f" :{port}"
        return label
    if isinstance(value, (list, tuple)):
        return ", ".join(_zone_target(item, zone_names) for item in value) or "Any"
    text = str(value or "").strip()
    return zone_names.get(text, text) or "Any"


def firewall_policies_from_legacy(
    raw: Iterable[dict], zone_names: dict[str, str] | None = None
) -> list[FirewallRule]:
    zone_names = zone_names or {}
    out: list[FirewallRule] = []
    for item in raw or []:
        protocol = item.get("protocol")
        out.append(
            FirewallRule(
                id=str(item.get("_id") or item.get("id") or ""),
                name=str(item.get("name") or item.get("description") or "Zone policy"),
                enabled=as_bool(item.get("enabled", True)),
                action=_action_label(item.get("action")),
                ruleset="Zone policy",
                protocol=_protocol_label(protocol),
                source=_zone_target(item.get("source"), zone_names),
                destination=_zone_target(item.get("destination"), zone_names),
                port="",
                description=str(item.get("description") or ""),
                order=as_int(item.get("index") or item.get("precedence"), 0) or None,
            )
        )
    out.sort(key=lambda rule: (rule.order or 0, rule.name.lower()))
    return out


_HEALTH_NAMES = {
    "www": "Internet",
    "wan": "WAN",
    "lan": "LAN",
    "wlan": "Wi-Fi",
    "vpn": "VPN",
    "security": "Security",
}


def health_from_legacy(raw: Iterable[dict]) -> list[HealthItem]:
    out: list[HealthItem] = []
    for item in raw or []:
        subsystem = str(item.get("subsystem") or item.get("name") or "").strip()
        status = str(item.get("status") or "").strip()
        users = as_int(item.get("num_user"), 0) + as_int(item.get("num_guest"), 0)
        detail_bits = []
        if item.get("wan_ip"):
            detail_bits.append(str(item["wan_ip"]))
        if item.get("isp_name"):
            detail_bits.append(str(item["isp_name"]))
        if item.get("num_user") is not None or item.get("num_guest") is not None:
            detail_bits.append(f"{users} client(s)")
        if item.get("latency") is not None:
            detail_bits.append(f"{as_int(item.get('latency'))} ms")
        down = as_optional_float(item.get("xput_down"))
        up = as_optional_float(item.get("xput_up"))
        throughput = []
        if down:
            throughput.append(f"↓ {down:.0f}")
        if up:
            throughput.append(f"↑ {up:.0f}")
        if throughput:
            detail_bits.append(" / ".join(throughput) + " Mbps")
        out.append(
            HealthItem(
                name=_HEALTH_NAMES.get(subsystem.lower(), subsystem.title() or "Health"),
                status=status,
                detail=" · ".join(detail_bits),
                wan_ip=str(item.get("wan_ip") or ""),
                isp=str(item.get("isp_name") or ""),
                uptime=as_int(item.get("uptime")),
                users=users if users else None,
                latency=as_optional_float(item.get("latency")),
                down=down,
                up=up,
            )
        )
    return out


def device_from_legacy(
    raw: dict,
    net_by_id: dict[str, Network],
    portconf_names: dict[str, str] | None = None,
) -> Device:
    model = str(raw.get("model") or "")
    device_type = str(raw.get("type") or "")
    entry = catalog.lookup(model, device_type)
    portconf_names = portconf_names or {}
    lag_members = _lag_members(raw)
    ports: list[Port] = []
    for p in raw.get("port_table") or []:
        idx = as_int(p.get("port_idx"))
        if not idx:
            continue
        net_id = str(p.get("native_networkconf_id") or "")
        network = net_by_id.get(net_id)
        profile_id = str(p.get("portconf_id") or "")
        ports.append(
            Port(
                idx=idx,
                name=str(p.get("name") or f"Port {idx}"),
                up=as_bool(p.get("up")),
                speed=as_int(p.get("speed")),
                media=_media(p),
                poe=as_bool(p.get("port_poe")) and as_bool(p.get("poe_enable")),
                poe_power=as_float(p.get("poe_power")),
                poe_mode=str(p.get("poe_mode") or ""),
                network_id=net_id,
                vlan=network.vlan if network else None,
                portconf=profile_id,
                profile=portconf_names.get(profile_id)
                or str(p.get("portconf_name") or p.get("profile") or ""),
                tagged_vlans=_tagged_vlans(p, net_by_id),
                disabled=_port_disabled(p),
                stp_state=_stp_state(p.get("stp_state")),
                lag=_port_lag(p, lag_members),
                rx_errors=as_int(p.get("rx_errors")),
                tx_errors=as_int(p.get("tx_errors")),
                rx_dropped=as_int(p.get("rx_dropped")),
                tx_dropped=as_int(p.get("tx_dropped")),
            )
        )

    uplink_raw = raw.get("uplink") if isinstance(raw.get("uplink"), dict) else {}
    uplink_type = "wireless" if str(uplink_raw.get("type") or "").lower() == "wireless" else "wired"
    uplink = None
    if uplink_raw:
        uplink = Uplink(
            parent_mac=str(uplink_raw.get("uplink_mac") or uplink_raw.get("mac") or "").lower(),
            port_idx=as_int(uplink_raw.get("port_idx")) or None,
            remote_port=as_int(
                uplink_raw.get("uplink_remote_port") or uplink_raw.get("remote_port")
            )
            or None,
            type=uplink_type,
            speed=as_int(uplink_raw.get("speed")),
            media=str(uplink_raw.get("media") or ""),
            rssi=as_dbm(uplink_raw.get("rssi")),
            lag=_port_lag(uplink_raw, lag_members),
        )

    lldp: list[LldpNeighbor] = []
    for item in raw.get("lldp_table") or []:
        chassis = str(item.get("chassis_id") or "")
        lldp.append(
            LldpNeighbor(
                mac=chassis.lower() if looks_like_mac(chassis) else "",
                name=str(item.get("system_name") or item.get("chassis_id") or ""),
                port=str(item.get("port_id") or ""),
                local_port=as_int(item.get("local_port_idx")) or None,
            )
        )

    name = str(raw.get("name") or raw.get("hostname") or entry.get("name") or model or "UniFi device")
    version, firmware_latest, firmware_update = _firmware_fields(raw)
    cpu, memory, temperature = _device_metrics(raw)
    poe_budget, poe_used = _poe_fields(raw, ports)
    return Device(
        mac=str(raw.get("mac") or "").lower(),
        name=name,
        model=model,
        model_name=str(entry.get("name") or model),
        type=device_type,
        family=str(entry.get("family") or "other"),
        ip=str(raw.get("lan_ip") or raw.get("ip") or ""),
        version=version,
        adopted=as_bool(raw.get("adopted", True)),
        state=as_int(raw.get("state"), 1),
        ports=ports,
        uplink=uplink,
        lldp=lldp,
        tags=[str(t) for t in raw.get("tags") or []],
        uptime=as_int(raw.get("uptime")),
        cpu=cpu,
        memory=memory,
        temperature=temperature,
        poe_budget=poe_budget,
        poe_used=poe_used,
        firmware_latest=firmware_latest,
        firmware_update=firmware_update,
    )


def client_from_legacy(raw: dict, net_by_id: dict[str, Network]) -> Client:
    net_id = str(raw.get("network_id") or "")
    network = net_by_id.get(net_id)
    vlan = as_int(raw.get("vlan"), 0) or (network.vlan if network else None)
    return Client(
        mac=str(raw.get("mac") or "").lower(),
        hostname=str(raw.get("hostname") or ""),
        alias=str(raw.get("name") or ""),
        ip=str(raw.get("ip") or ""),
        wired=as_bool(raw.get("is_wired")),
        switch_mac=str(raw.get("sw_mac") or "").lower(),
        switch_port=as_int(raw.get("sw_port")) or None,
        ap_mac=str(raw.get("ap_mac") or "").lower(),
        essid=str(raw.get("essid") or ""),
        signal=as_dbm(raw.get("signal")),
        vlan=vlan,
        network_id=net_id,
        online=True,
    )


def build_snapshot(
    *,
    site: str,
    site_name: str,
    devices: list[Device],
    clients: list[Client],
    networks: list[Network],
    wlans: list[Wlan] | None = None,
    firewall_rules: list[FirewallRule] | None = None,
    health: list[HealthItem] | None = None,
    controller: str,
    mode: str,
    warnings: list[str] | None = None,
) -> Snapshot:
    return Snapshot(
        site=site,
        site_name=site_name,
        devices=devices,
        clients=clients,
        networks=networks,
        wlans=list(wlans or []),
        firewall_rules=list(firewall_rules or []),
        health=list(health or []),
        generated_at=utcnow().astimezone(timezone.utc),
        controller=controller,
        mode=mode,
        warnings=list(warnings or []),
    )


def device_from_integration(raw: dict) -> Device:
    """Best-effort mapping for the official integration API.

    Device payloads differ between Network versions; unknown fields are ignored
    and a device without interfaces still renders as a card.
    """
    model = str(raw.get("model") or "")
    device_type = str(raw.get("type") or "")
    entry = catalog.lookup(model, device_type)
    lag_members = _lag_members(raw)
    ports: list[Port] = []
    interfaces = raw.get("interfaces") or raw.get("portTable") or raw.get("ports") or []
    if isinstance(interfaces, dict):
        interfaces = list(interfaces.values())
    for position, item in enumerate(interfaces or [], start=1):
        if not isinstance(item, dict):
            continue
        idx = as_int(item.get("idx") or item.get("portIdx") or item.get("index"), position)
        status = str(item.get("status") or "").upper()
        up = as_bool(item.get("up")) or status in ("UP", "ACTIVE", "CONNECTED")
        ports.append(
            Port(
                idx=idx,
                name=str(item.get("name") or f"Port {idx}"),
                up=up,
                speed=mbps(item.get("speed")),
                media=str(item.get("media") or "GE").upper(),
                poe=as_bool(item.get("poe")) or as_bool(item.get("poeEnabled")),
                poe_power=as_float(item.get("poePower")),
                vlan=as_int(item.get("vlan"), 0) or None,
                portconf=str(item.get("portProfileId") or item.get("portconfId") or ""),
                profile=str(
                    item.get("portProfile")
                    or item.get("portProfileName")
                    or item.get("profile")
                    or ""
                ),
                tagged_vlans=_int_values(
                    item.get("taggedVlans")
                    or item.get("tagged_vlans")
                    or item.get("taggedVlan")
                ),
                disabled=as_bool(item.get("disabled")) or status == "DISABLED",
                stp_state=_stp_state(item.get("stpState") or item.get("stp_state")),
                lag=_port_lag(item, lag_members),
                rx_errors=as_int(item.get("rxErrors") or item.get("rx_errors")),
                tx_errors=as_int(item.get("txErrors") or item.get("tx_errors")),
                rx_dropped=as_int(item.get("rxDropped") or item.get("rx_dropped")),
                tx_dropped=as_int(item.get("txDropped") or item.get("tx_dropped")),
            )
        )

    uplink = None
    uplink_raw = raw.get("uplink") if isinstance(raw.get("uplink"), dict) else {}
    if uplink_raw:
        parent = str(
            uplink_raw.get("uplink_mac")
            or uplink_raw.get("mac")
            or uplink_raw.get("deviceMac")
            or ""
        ).lower()
        uplink = Uplink(
            parent_mac=parent,
            port_idx=as_int(uplink_raw.get("port_idx") or uplink_raw.get("portIdx")) or None,
            remote_port=as_int(
                uplink_raw.get("uplinkRemotePort")
                or uplink_raw.get("remotePort")
                or uplink_raw.get("uplink_remote_port")
            )
            or None,
            type="wireless" if str(uplink_raw.get("type") or "").lower() == "wireless" else "wired",
            speed=mbps(uplink_raw.get("speed")),
            lag=_port_lag(uplink_raw, lag_members),
        )

    name = str(raw.get("name") or entry.get("name") or model or "UniFi device")
    version, firmware_latest, firmware_update = _firmware_fields(raw)
    cpu, memory, temperature = _device_metrics(raw)
    poe_budget, poe_used = _poe_fields(raw, ports)
    return Device(
        mac=str(raw.get("mac") or raw.get("macAddress") or "").lower(),
        name=name,
        model=model,
        model_name=str(entry.get("name") or model),
        type=device_type,
        family=str(entry.get("family") or "other"),
        ip=str(
            raw.get("lanIp") or raw.get("lan_ip") or raw.get("ipAddress") or raw.get("ip") or ""
        ),
        version=version,
        adopted=True,
        state=1 if str(raw.get("state") or "").upper() in ("ONLINE", "CONNECTED", "1", "") else 0,
        ports=ports,
        uplink=uplink,
        tags=[str(t) for t in raw.get("tags") or []],
        uptime=as_int(raw.get("uptimeSec") or raw.get("uptime")),
        cpu=cpu,
        memory=memory,
        temperature=temperature,
        poe_budget=poe_budget,
        poe_used=poe_used,
        firmware_latest=firmware_latest,
        firmware_update=firmware_update,
    )


def _integration_client_online(raw: dict) -> bool:
    # The official integration API can list known-but-disconnected clients.
    # Honour an explicit status when present so "hide offline" works there too.
    for key in ("online", "isOnline", "connected", "isConnected"):
        if key in raw and raw[key] is not None:
            return as_bool(raw[key])
    status = str(raw.get("status") or raw.get("state") or "").strip().upper()
    if status in ("OFFLINE", "DISCONNECTED", "INACTIVE", "0", "FALSE"):
        return False
    return True


def client_from_integration(raw: dict) -> Client:
    return Client(
        mac=str(raw.get("mac") or raw.get("macAddress") or "").lower(),
        hostname=str(raw.get("hostname") or ""),
        alias=str(raw.get("name") or ""),
        ip=str(raw.get("ipAddress") or raw.get("ip") or ""),
        wired=str(raw.get("type") or "").upper() == "WIRED" or as_bool(raw.get("isWired")),
        switch_mac=str(raw.get("switchMac") or raw.get("sw_mac") or "").lower(),
        switch_port=as_int(raw.get("switchPort") or raw.get("sw_port")) or None,
        ap_mac=str(raw.get("apMac") or raw.get("ap_mac") or "").lower(),
        essid=str(raw.get("essid") or raw.get("wifiName") or ""),
        signal=as_dbm(raw.get("signal")),
        vlan=as_int(raw.get("vlan"), 0) or None,
        online=_integration_client_online(raw),
    )


def wlans_from_integration(raw: Iterable[dict], net_by_id: dict[str, Network]) -> list[Wlan]:
    out: list[Wlan] = []
    for item in raw or []:
        network = item.get("network") if isinstance(item.get("network"), dict) else {}
        net_id = str(
            item.get("networkId")
            or item.get("network_id")
            or network.get("id")
            or ""
        )
        resolved = net_by_id.get(net_id)
        security = item.get("security")
        if isinstance(security, (list, tuple)):
            security = "/".join(str(value) for value in security if value)
        band = item.get("band") or item.get("bands") or item.get("wlanBand") or ""
        if isinstance(band, (list, tuple)):
            band = "/".join(str(value) for value in band if value)
        hidden = item.get("hideSsid")
        if hidden is None:
            hidden = item.get("hidden")
        out.append(
            Wlan(
                id=str(item.get("id") or item.get("_id") or ""),
                name=str(item.get("name") or item.get("ssid") or "SSID"),
                enabled=as_bool(item.get("enabled", True)),
                security=_wlan_security({"security": security}),
                network_id=net_id,
                vlan=resolved.vlan if resolved else (as_int(item.get("vlan"), 0) or None),
                band=_wlan_band({"band": band}),
                guest=as_bool(item.get("guest") or item.get("isGuest")),
                hidden=as_bool(hidden),
                mac_filter=_wlan_mac_filter(item),
            )
        )
    out.sort(key=lambda wlan: (not wlan.enabled, wlan.name.lower()))
    return out


def firewall_rules_from_integration(raw: Iterable[dict]) -> list[FirewallRule]:
    out: list[FirewallRule] = []
    for item in raw or []:
        out.append(
            FirewallRule(
                id=str(item.get("id") or item.get("_id") or ""),
                name=str(item.get("name") or item.get("description") or "Firewall rule"),
                enabled=as_bool(item.get("enabled", True)),
                action=_action_label(item.get("action")),
                ruleset=str(item.get("ruleset") or item.get("scope") or "Rule").replace("_", " ").title(),
                protocol=_protocol_label(item.get("protocol")),
                source=_zone_target(item.get("source"), {}),
                destination=_zone_target(item.get("destination"), {}),
                port=_rule_ports(item),
                description=str(item.get("description") or ""),
                order=as_int(item.get("index") or item.get("precedence"), 0) or None,
            )
        )
    out.sort(key=lambda rule: (rule.ruleset, rule.order or 0, rule.name.lower()))
    return out

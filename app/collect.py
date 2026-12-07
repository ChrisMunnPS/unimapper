"""Normalise raw UniFi payloads into the typed Snapshot model."""

from __future__ import annotations

import re
from datetime import timezone
from typing import Any, Iterable

from app import catalog
from app.models import Client, Device, LldpNeighbor, Network, Port, Snapshot, Uplink, utcnow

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


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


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


def networks_from_legacy(raw: Iterable[dict]) -> list[Network]:
    out: list[Network] = []
    for item in raw or []:
        out.append(
            Network(
                id=str(item.get("_id") or item.get("id") or ""),
                name=str(item.get("name") or "Network"),
                vlan=as_int(item.get("vlan"), 0) or None,
                purpose=str(item.get("purpose") or ""),
                subnet=str(item.get("ip_subnet") or item.get("subnet") or ""),
            )
        )
    return out


def device_from_legacy(raw: dict, net_by_id: dict[str, Network]) -> Device:
    model = str(raw.get("model") or "")
    device_type = str(raw.get("type") or "")
    entry = catalog.lookup(model, device_type)
    ports: list[Port] = []
    for p in raw.get("port_table") or []:
        idx = as_int(p.get("port_idx"))
        if not idx:
            continue
        net_id = str(p.get("native_networkconf_id") or "")
        network = net_by_id.get(net_id)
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
                portconf=str(p.get("portconf_id") or ""),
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
            rssi=as_int(uplink_raw.get("rssi"), 0) or None,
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
    return Device(
        mac=str(raw.get("mac") or "").lower(),
        name=name,
        model=model,
        model_name=str(entry.get("name") or model),
        type=device_type,
        family=str(entry.get("family") or "other"),
        ip=str(raw.get("ip") or ""),
        version=str(raw.get("version") or raw.get("firmware") or ""),
        adopted=as_bool(raw.get("adopted", True)),
        state=as_int(raw.get("state"), 1),
        ports=ports,
        uplink=uplink,
        lldp=lldp,
        tags=[str(t) for t in raw.get("tags") or []],
        uptime=as_int(raw.get("uptime")),
    )


def client_from_legacy(raw: dict, net_by_id: dict[str, Network]) -> Client:
    net_id = str(raw.get("network_id") or "")
    network = net_by_id.get(net_id)
    vlan = as_int(raw.get("vlan"), 0) or (network.vlan if network else None)
    return Client(
        mac=str(raw.get("mac") or "").lower(),
        hostname=str(raw.get("hostname") or raw.get("name") or ""),
        ip=str(raw.get("ip") or ""),
        wired=as_bool(raw.get("is_wired")),
        switch_mac=str(raw.get("sw_mac") or "").lower(),
        switch_port=as_int(raw.get("sw_port")) or None,
        ap_mac=str(raw.get("ap_mac") or "").lower(),
        essid=str(raw.get("essid") or ""),
        signal=as_int(raw.get("signal")) if raw.get("signal") is not None else None,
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
        )

    name = str(raw.get("name") or entry.get("name") or model or "UniFi device")
    return Device(
        mac=str(raw.get("mac") or raw.get("macAddress") or "").lower(),
        name=name,
        model=model,
        model_name=str(entry.get("name") or model),
        type=device_type,
        family=str(entry.get("family") or "other"),
        ip=str(raw.get("ipAddress") or raw.get("ip") or ""),
        version=str(raw.get("firmwareVersion") or raw.get("version") or ""),
        adopted=True,
        state=1 if str(raw.get("state") or "").upper() in ("ONLINE", "CONNECTED", "1", "") else 0,
        ports=ports,
        uplink=uplink,
        tags=[str(t) for t in raw.get("tags") or []],
    )


def client_from_integration(raw: dict) -> Client:
    return Client(
        mac=str(raw.get("mac") or raw.get("macAddress") or "").lower(),
        hostname=str(raw.get("name") or raw.get("hostname") or ""),
        ip=str(raw.get("ipAddress") or raw.get("ip") or ""),
        wired=str(raw.get("type") or "").upper() == "WIRED" or as_bool(raw.get("isWired")),
        switch_mac=str(raw.get("switchMac") or raw.get("sw_mac") or "").lower(),
        switch_port=as_int(raw.get("switchPort") or raw.get("sw_port")) or None,
        ap_mac=str(raw.get("apMac") or raw.get("ap_mac") or "").lower(),
        essid=str(raw.get("essid") or raw.get("wifiName") or ""),
        signal=as_int(raw.get("signal")) if raw.get("signal") is not None else None,
        vlan=as_int(raw.get("vlan"), 0) or None,
        online=True,
    )

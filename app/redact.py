"""Redaction for read-only shared topology links.

Sharing a diagram usually means sending it outside the operations team. This
module produces a copy of a snapshot with addresses, MACs and client hostnames
replaced by stable placeholders, while keeping the topology readable: device
names, models, links, VLANs and SSIDs stay intact.

Placeholders are stable within one snapshot, so an AP still appears attached to
the same switch port and a client still maps to the same masked address.
"""

from __future__ import annotations

import copy
import re
from typing import Optional

from app.models import Snapshot

_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_MAC = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")


class _IpMasker:
    def __init__(self) -> None:
        self._map: dict[str, str] = {}

    def get(self, value: str) -> str:
        text = (value or "").strip()
        if not text:
            return ""
        if text not in self._map:
            index = len(self._map) % 254 + 1
            block = 192 if len(self._map) < 254 else 198
            self._map[text] = f"{block}.0.2.{index}"
        return self._map[text]

    def text(self, value: str) -> str:
        return _IPV4.sub(lambda match: self.get(match.group(0)), value or "")


class _MacMasker:
    def __init__(self) -> None:
        self._map: dict[str, str] = {}

    def get(self, value: str) -> str:
        text = (value or "").strip()
        if not text:
            return ""
        key = text.lower()
        if key not in self._map:
            index = len(self._map) + 1
            self._map[key] = f"02:00:00:00:{(index >> 8) & 0xFF:02x}:{index & 0xFF:02x}"
        return self._map[key]

    def text(self, value: str) -> str:
        return _MAC.sub(lambda match: self.get(match.group(0)), value or "")


def redact_snapshot(snapshot: Snapshot, *, controller: str = "hidden for shared link") -> Snapshot:
    """Return a masked copy suitable for a public link or a shared export."""
    redacted = copy.deepcopy(snapshot)
    ips = _IpMasker()
    macs = _MacMasker()

    # Assign MAC placeholders first so every reference resolves to the same
    # value (uplinks, LLDP neighbours, client attachment points).
    for device in redacted.devices:
        macs.get(device.mac)
        if device.uplink:
            macs.get(device.uplink.parent_mac)
        for neighbour in device.lldp:
            macs.get(neighbour.mac)
    for client in redacted.clients:
        macs.get(client.mac)
        macs.get(client.switch_mac)
        macs.get(client.ap_mac)

    for device in redacted.devices:
        device.mac = macs.get(device.mac)
        device.ip = ips.get(device.ip)
        if device.uplink:
            device.uplink.parent_mac = macs.get(device.uplink.parent_mac)
        for neighbour in device.lldp:
            neighbour.mac = macs.get(neighbour.mac)

    for index, client in enumerate(redacted.clients, start=1):
        client.mac = macs.get(client.mac)
        client.switch_mac = macs.get(client.switch_mac)
        client.ap_mac = macs.get(client.ap_mac)
        client.ip = ips.get(client.ip)
        if (client.hostname or "").strip() or (client.alias or "").strip():
            client.hostname = f"Client {index}"
            client.alias = ""

    for network in redacted.networks:
        if network.subnet:
            address, _, prefix = network.subnet.partition("/")
            network.subnet = ips.get(address) + (f"/{prefix}" if prefix else "")
        network.gateway = ips.get(network.gateway)
        network.dhcp_start = ips.get(network.dhcp_start)
        network.dhcp_stop = ips.get(network.dhcp_stop)
        network.dns = [ips.get(item) for item in network.dns]

    for item in redacted.health:
        item.wan_ip = ips.get(item.wan_ip)
        item.detail = ips.text(macs.text(item.detail))

    for rule in redacted.firewall_rules:
        rule.source = ips.text(macs.text(rule.source))
        rule.destination = ips.text(macs.text(rule.destination))
        rule.description = ips.text(macs.text(rule.description))

    for wlan in redacted.wlans:
        if wlan.mac_filter:
            wlan.mac_filter = macs.text(wlan.mac_filter)

    redacted.controller = controller
    redacted.warnings = [ips.text(macs.text(warning)) for warning in redacted.warnings]
    return redacted


def sensitive_values(snapshot: Snapshot) -> list[str]:
    """Values that a redacted snapshot must no longer contain (for tests/audits)."""
    values: list[str] = []
    for device in snapshot.devices:
        if device.ip:
            values.append(device.ip)
        if device.mac:
            values.append(device.mac)
    for client in snapshot.clients:
        for value in (client.ip, client.mac, client.switch_mac, client.ap_mac):
            if value:
                values.append(value)
        if client.hostname:
            values.append(client.hostname)
        if client.alias:
            values.append(client.alias)
    for network in snapshot.networks:
        for value in (network.subnet, network.gateway, network.dhcp_start, network.dhcp_stop):
            if value:
                values.append(value)
        values.extend(item for item in network.dns if item)
    for item in snapshot.health:
        if item.wan_ip:
            values.append(item.wan_ip)
    for rule in snapshot.firewall_rules:
        for value in (rule.source, rule.destination, rule.description):
            if not value:
                continue
            values.extend(_IPV4.findall(value))
            values.extend(_MAC.findall(value))
    return values


def contains_any(text: str, values: list[str]) -> Optional[str]:
    for value in values:
        if value and value.lower() in (text or "").lower():
            return value
    return None

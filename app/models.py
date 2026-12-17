"""Typed domain models shared by collectors, graph builder and emitters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Port:
    idx: int
    name: str = ""
    up: bool = False
    speed: int = 0  # Mbps
    media: str = "GE"
    poe: bool = False
    poe_power: float = 0.0
    poe_mode: str = ""
    network_id: str = ""
    vlan: Optional[int] = None
    portconf: str = ""
    # Human-readable port profile ("Trunk-All", "AP-PoE"). Kept separate from
    # the controller id so the diagram can show something operators recognise.
    profile: str = ""
    # 802.1Q tagged VLANs. A non-empty list marks the port as a trunk.
    tagged_vlans: list[int] = field(default_factory=list)
    disabled: bool = False
    # forwarding | blocking | discarding | learning | listening | disabled
    stp_state: str = ""
    # LAG name when the port is a member of an aggregated link.
    lag: str = ""
    rx_errors: int = 0
    tx_errors: int = 0
    rx_dropped: int = 0
    tx_dropped: int = 0

    @property
    def errors(self) -> int:
        return self.rx_errors + self.tx_errors

    @property
    def drops(self) -> int:
        return self.rx_dropped + self.tx_dropped


@dataclass
class Uplink:
    parent_mac: str = ""
    # Local port on this device (the child end of the cable).
    port_idx: Optional[int] = None
    # Port on the parent device, from `uplink_remote_port` or parent LLDP.
    remote_port: Optional[int] = None
    type: str = "wired"  # wired | wireless
    speed: int = 0
    media: str = ""
    rssi: Optional[int] = None
    # LAG name when the uplink is carried by an aggregated link.
    lag: str = ""


@dataclass
class LldpNeighbor:
    mac: str = ""
    name: str = ""
    port: str = ""
    local_port: Optional[int] = None


@dataclass
class Device:
    mac: str
    name: str
    model: str = ""
    model_name: str = ""
    type: str = ""  # ugw | usw | uap | udm | uxg | usp | unvr
    family: str = ""  # gateway | switch | ap | pdu | nvr | other
    ip: str = ""
    version: str = ""
    adopted: bool = True
    state: int = 1
    ports: list[Port] = field(default_factory=list)
    uplink: Optional[Uplink] = None
    lldp: list[LldpNeighbor] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    site: str = "default"
    uptime: int = 0
    cpu: Optional[float] = None
    memory: Optional[float] = None
    temperature: Optional[float] = None
    poe_budget: float = 0.0
    poe_used: float = 0.0
    firmware_latest: str = ""
    firmware_update: bool = False

    @property
    def online(self) -> bool:
        # UniFi reports state 1 for connected, 0/2/4/5 for various offline states.
        return self.state == 1 and self.adopted


@dataclass
class Client:
    mac: str
    hostname: str = ""
    # Operator-supplied name from the UniFi client list. Aliases are curated,
    # so they win over the DHCP-supplied hostname (which can be stale when the
    # controller reuses an address).
    alias: str = ""
    ip: str = ""
    wired: bool = True
    switch_mac: str = ""
    switch_port: Optional[int] = None
    ap_mac: str = ""
    essid: str = ""
    signal: Optional[int] = None
    vlan: Optional[int] = None
    network_id: str = ""
    online: bool = True

    @property
    def display_name(self) -> str:
        """Alias first, then DHCP hostname, then the MAC address."""
        return (
            (self.alias or "").strip()
            or (self.hostname or "").strip()
            or (self.mac or "").strip()
        )


@dataclass
class Network:
    id: str
    name: str
    vlan: Optional[int] = None
    purpose: str = ""
    subnet: str = ""
    enabled: bool = True
    gateway: str = ""
    dhcp_enabled: bool = False
    dhcp_start: str = ""
    dhcp_stop: str = ""
    dns: list[str] = field(default_factory=list)
    domain: str = ""


@dataclass
class Wlan:
    id: str
    name: str
    enabled: bool = True
    security: str = ""
    network_id: str = ""
    vlan: Optional[int] = None
    band: str = ""
    guest: bool = False
    hidden: bool = False
    mac_filter: str = ""


@dataclass
class FirewallRule:
    id: str = ""
    name: str = ""
    enabled: bool = True
    action: str = ""
    ruleset: str = ""
    protocol: str = ""
    source: str = ""
    destination: str = ""
    port: str = ""
    description: str = ""
    order: Optional[int] = None


@dataclass
class HealthItem:
    name: str
    status: str = ""
    detail: str = ""
    wan_ip: str = ""
    isp: str = ""
    uptime: int = 0
    users: Optional[int] = None
    latency: Optional[float] = None
    down: Optional[float] = None
    up: Optional[float] = None


@dataclass
class Snapshot:
    site: str
    site_name: str
    devices: list[Device] = field(default_factory=list)
    clients: list[Client] = field(default_factory=list)
    networks: list[Network] = field(default_factory=list)
    wlans: list[Wlan] = field(default_factory=list)
    firewall_rules: list[FirewallRule] = field(default_factory=list)
    health: list[HealthItem] = field(default_factory=list)
    generated_at: datetime = field(default_factory=utcnow)
    controller: str = ""
    mode: str = "demo"
    warnings: list[str] = field(default_factory=list)

    def device_by_mac(self, mac: str) -> Optional[Device]:
        mac = (mac or "").lower()
        for dev in self.devices:
            if dev.mac.lower() == mac:
                return dev
        return None

    def network_by_id(self, net_id: str) -> Optional[Network]:
        for net in self.networks:
            if net.id == net_id:
                return net
        return None


@dataclass
class Node:
    id: str
    kind: str  # internet | gateway | switch | ap | pdu | nvr | client | unmanaged | other
    label: str
    sublabel: str = ""
    width: float = 120
    height: float = 44
    mac: str = ""
    ports: list[Port] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    x: float = 0
    y: float = 0
    # Optional container cell. Locations nests devices inside racks and racks
    # inside buildings; coordinates stay absolute on the graph and the draw.io
    # emitter converts them to parent-relative geometry.
    parent: str = ""

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height


@dataclass
class Edge:
    id: str
    source: str
    target: str
    label: str = ""
    kind: str = "copper"  # copper | fiber | wireless | lldp | client
    source_port: Optional[int] = None
    target_port: Optional[int] = None
    meta: dict = field(default_factory=dict)


@dataclass
class Graph:
    title: str
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    legend: bool = True
    width: float = 0
    height: float = 0

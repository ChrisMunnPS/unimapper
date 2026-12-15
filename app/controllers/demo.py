"""A realistic demo site so UniMapper runs before it ever touches a controller."""

from __future__ import annotations

from app import catalog
from app.controllers.base import ControllerClient, ControllerStatus, SiteInfo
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

# Stable demo MACs
UDM = "24:5a:4c:00:00:01"
SW_A = "74:ac:b9:10:00:10"
SW_B = "74:ac:b9:10:00:20"
SW_FLEX = "74:ac:b9:10:00:25"
AP1 = "9c:05:d6:00:00:30"
AP2 = "9c:05:d6:00:00:31"
AP3 = "9c:05:d6:00:00:32"
AP4 = "9c:05:d6:00:00:33"
PDU = "74:ac:b9:10:00:40"


def _ports(
    count: int,
    up: set[int] | None = None,
    poe: set[int] | None = None,
    *,
    vlan: int = 1,
    network_id: str = "net-default",
    sfp: set[int] | None = None,
    speed: int = 1000,
    trunks: dict[int, list[int]] | None = None,
    profiles: dict[int, str] | None = None,
    disabled: set[int] | None = None,
    stp: dict[int, str] | None = None,
    lags: dict[int, str] | None = None,
) -> list[Port]:
    up = up or set()
    poe = poe or set()
    sfp = sfp or set()
    trunks = trunks or {}
    profiles = profiles or {}
    disabled = disabled or set()
    stp = stp or {}
    lags = lags or {}
    out: list[Port] = []
    for i in range(1, count + 1):
        is_sfp = i in sfp
        out.append(
            Port(
                idx=i,
                name=f"Port {i}",
                up=i in up,
                speed=10000 if is_sfp else (speed if i in up else 0),
                media="SFP+" if is_sfp else "GE",
                poe=i in poe,
                poe_power=6.5 if i in poe and i in up else 0.0,
                poe_mode="auto" if i in poe else "",
                network_id=network_id,
                vlan=vlan,
                profile=profiles.get(i, ""),
                tagged_vlans=list(trunks.get(i, [])),
                disabled=i in disabled,
                stp_state=stp.get(i, ""),
                lag=lags.get(i, ""),
            )
        )
    return out


def _device(
    mac: str,
    name: str,
    model: str,
    device_type: str,
    ip: str,
    *,
    ports: list[Port] | None = None,
    uplink: Uplink | None = None,
    version: str = "7.1.2",
    lldp: list[LldpNeighbor] | None = None,
    tags: list[str] | None = None,
    cpu: float | None = None,
    memory: float | None = None,
    temperature: float | None = None,
    poe_budget: float = 0.0,
    poe_used: float = 0.0,
    firmware_latest: str = "",
    firmware_update: bool = False,
    uptime: int = 0,
) -> Device:
    entry = catalog.lookup(model, device_type)
    return Device(
        mac=mac,
        name=name,
        model=model,
        model_name=entry.get("name", model),
        type=device_type,
        family=entry.get("family", "other"),
        ip=ip,
        version=version,
        ports=ports or [],
        uplink=uplink,
        lldp=lldp or [],
        tags=tags or [],
        cpu=cpu,
        memory=memory,
        temperature=temperature,
        poe_budget=poe_budget,
        poe_used=poe_used,
        firmware_latest=firmware_latest,
        firmware_update=firmware_update,
        uptime=uptime,
    )


def demo_snapshot() -> Snapshot:
    networks = [
        Network(
            id="net-default",
            name="Default",
            vlan=1,
            purpose="corporate",
            subnet="10.0.0.0/24",
            gateway="10.0.0.1",
            dhcp_enabled=True,
            dhcp_start="10.0.0.100",
            dhcp_stop="10.0.0.240",
            dns=["1.1.1.1", "9.9.9.9"],
            domain="home.arpa",
        ),
        Network(
            id="net-iot",
            name="IoT",
            vlan=20,
            purpose="corporate",
            subnet="10.0.20.0/24",
            gateway="10.0.20.1",
            dhcp_enabled=True,
            dhcp_start="10.0.20.100",
            dhcp_stop="10.0.20.200",
            dns=["10.0.0.1"],
            domain="iot.home.arpa",
        ),
        Network(
            id="net-guest",
            name="Guest",
            vlan=30,
            purpose="guest",
            subnet="10.0.30.0/24",
            gateway="10.0.30.1",
            dhcp_enabled=True,
            dhcp_start="10.0.30.50",
            dhcp_stop="10.0.30.250",
            dns=["10.0.0.1"],
        ),
    ]
    wlans = [
        Wlan(
            id="wlan-home",
            name="Home",
            security="WPA2",
            network_id="net-default",
            vlan=1,
            band="2.4 + 5 GHz",
        ),
        Wlan(
            id="wlan-iot",
            name="IoT",
            security="WPA2",
            network_id="net-iot",
            vlan=20,
            band="2.4 GHz",
        ),
        Wlan(
            id="wlan-guest",
            name="Guest",
            security="WPA2",
            network_id="net-guest",
            vlan=30,
            band="5 GHz",
            guest=True,
        ),
    ]
    firewall_rules = [
        FirewallRule(
            id="rule-block-guest",
            name="Block Guest to LAN",
            action="Block",
            ruleset="Guest in",
            protocol="All",
            source="Guest network",
            destination="Default network",
            description="Guest isolation",
        ),
        FirewallRule(
            id="rule-guest-dns",
            name="Allow Guest DNS",
            action="Allow",
            ruleset="Guest in",
            protocol="UDP",
            source="Guest network",
            destination="Any",
            port="dst 53",
        ),
        FirewallRule(
            id="rule-iot-lan",
            name="Block IoT to LAN",
            action="Block",
            ruleset="LAN in",
            protocol="All",
            source="IoT network",
            destination="Default network",
            description="Keep IoT devices off the trusted LAN",
        ),
        FirewallRule(
            id="rule-wan-established",
            name="Allow established sessions",
            action="Allow",
            ruleset="WAN in",
            protocol="All",
            source="Any",
            destination="Any",
            description="Stateful return traffic",
        ),
        FirewallRule(
            id="rule-wan-drop-invalid",
            name="Drop invalid packets",
            action="Block",
            ruleset="WAN in",
            protocol="All",
            source="Any",
            destination="Any",
        ),
        FirewallRule(
            id="rule-lab-ssh",
            name="Lab SSH",
            enabled=False,
            action="Allow",
            ruleset="LAN in",
            protocol="TCP",
            source="10.0.0.0/24",
            destination="10.0.0.10",
            port="dst 22",
            description="Temporarily disabled",
        ),
    ]
    health = [
        HealthItem(
            name="Internet",
            status="ok",
            detail="203.0.113.42 · Example Fiber",
            wan_ip="203.0.113.42",
            isp="Example Fiber",
        ),
        HealthItem(
            name="WAN",
            status="ok",
            detail="1 Gbps · 4 ms · ↓ 940 / ↑ 120 Mbps",
            uptime=1_742_400,
            latency=4,
            down=940,
            up=120,
        ),
        HealthItem(name="LAN", status="ok", detail="9 devices · 10 clients", users=10),
        HealthItem(name="Wi-Fi", status="ok", detail="3 SSIDs · 5 wireless clients", users=5),
    ]

    udm = _device(
        UDM,
        "UDM-Pro",
        "UDMPRO",
        "udm",
        "10.0.0.1",
        ports=_ports(
            9,
            up={1, 2, 3, 9},
            speed=2500,
            profiles={1: "LAG-Core", 3: "LAG-Core", 9: "Uplink"},
            lags={1: "LAG-Core", 3: "LAG-Core"},
        ),
        version="4.0.6",
        tags=["core", "building:Main", "rack:Core"],
        cpu=18.4,
        memory=62.1,
        temperature=46.0,
        firmware_latest="4.0.8",
        firmware_update=True,
        uptime=1_768_920,
    )
    switch_a = _device(
        SW_A,
        "SW-Core",
        "USL24P",
        "usw",
        "10.0.0.2",
        ports=_ports(
            26,
            up={1, 2, 5, 6, 7, 8, 12, 13, 20, 21, 24, 25},
            poe={1, 5, 6, 7, 12},
            sfp={25, 26},
            trunks={8: [10, 20], 25: [1, 10, 20, 30], 26: [1, 10, 20, 30]},
            profiles={
                1: "LAG-Core",
                2: "LAG-Core",
                5: "AP-PoE",
                6: "AP-PoE",
                7: "AP-PoE",
                8: "Trunk-All",
                12: "Access-PoE",
                13: "Access",
                20: "Access",
                21: "Access",
                24: "Access",
                25: "Trunk-All",
                26: "Trunk-All",
            },
            disabled={26},
            stp={8: "blocking"},
            lags={1: "LAG-Core", 2: "LAG-Core"},
        ),
        uplink=Uplink(
            parent_mac=UDM,
            port_idx=1,
            remote_port=1,
            speed=2500,
            media="GE",
            lag="LAG-Core",
        ),
        lldp=[
            LldpNeighbor(
                mac="aa:bb:cc:00:11:22",
                name="TP-Link TL-SG108",
                port="Port 8",
                local_port=24,
            )
        ],
        tags=["core", "rack", "building:Main", "rack:Core"],
        cpu=14.0,
        memory=44.2,
        temperature=58.0,
        poe_budget=95.0,
        poe_used=32.5,
        firmware_latest="7.1.5",
        firmware_update=True,
        uptime=1_742_400,
    )
    switch_b = _device(
        SW_B,
        "SW-Office",
        "USL8P",
        "usw",
        "10.0.0.3",
        ports=_ports(
            8,
            up={1, 3, 4, 8},
            poe={1, 3},
            vlan=20,
            network_id="net-iot",
            profiles={1: "Uplink", 3: "AP-PoE", 4: "Access", 8: "Trunk-All"},
            trunks={8: [1, 20, 30]},
            stp={8: "blocking"},
        ),
        uplink=Uplink(parent_mac=UDM, port_idx=1, remote_port=2, speed=1000, media="GE"),
        tags=["office", "building:Main", "rack:Office"],
        cpu=8.1,
        memory=34.0,
        temperature=49.0,
        poe_budget=60.0,
        poe_used=13.0,
        uptime=864_000,
    )
    flex = _device(
        SW_FLEX,
        "SW-Flex-Attic",
        "USWFLEX",
        "usw",
        "10.0.0.12",
        ports=_ports(
            5,
            up={1, 2},
            poe={2},
            vlan=20,
            network_id="net-iot",
            profiles={1: "Uplink", 2: "Camera-PoE"},
        ),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=12, speed=1000, media="GE"),
        tags=["attic", "building:Main", "rack:Attic"],
        cpu=6.2,
        memory=30.5,
        temperature=47.0,
        poe_budget=20.0,
        poe_used=6.5,
        uptime=432_000,
    )
    ap1 = _device(
        AP1,
        "AP-Lobby",
        "U6ENT",
        "uap",
        "10.0.0.4",
        ports=_ports(1, up={1}, speed=2500, profiles={1: "AP"}),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=5, speed=2500, media="GE"),
        tags=["lobby", "building:Main", "rack:Core"],
        cpu=11.5,
        memory=38.4,
        temperature=52.0,
        uptime=259_200,
    )
    ap2 = _device(
        AP2,
        "AP-Office",
        "U6PRO",
        "uap",
        "10.0.0.5",
        ports=_ports(1, up={1}, profiles={1: "AP"}),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=6, speed=1000, media="GE"),
        tags=["office", "building:Main", "rack:Core"],
        cpu=9.2,
        memory=33.1,
        temperature=50.0,
        uptime=172_800,
    )
    ap3 = _device(
        AP3,
        "AP-Attic",
        "U6MESH",
        "uap",
        "10.0.0.6",
        ports=_ports(1, up={1}, profiles={1: "AP"}),
        uplink=Uplink(parent_mac=SW_FLEX, port_idx=1, remote_port=2, speed=1000, media="GE"),
        tags=["attic", "building:Main", "rack:Attic"],
        cpu=7.4,
        memory=29.8,
        temperature=49.0,
        uptime=518_400,
    )
    ap4 = _device(
        AP4,
        "AP-Guest",
        "U7PRO",
        "uap",
        "10.0.0.7",
        ports=_ports(1, up={1}, speed=2500, profiles={1: "AP"}),
        uplink=Uplink(parent_mac=SW_B, port_idx=1, remote_port=3, speed=1000, media="GE"),
        tags=["guest", "building:Main", "rack:Office"],
        cpu=12.8,
        memory=40.2,
        temperature=54.0,
        uptime=86_400,
    )
    pdu = _device(
        PDU,
        "PDU-Rack",
        "USPPDU",
        "usp",
        "10.0.0.8",
        ports=_ports(8, up={1, 2, 3, 4, 5}, vlan=1),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=13, speed=1000, media="GE"),
        tags=["rack", "building:Main", "rack:Core"],
        cpu=5.0,
        memory=22.0,
        temperature=41.0,
        uptime=1_296_000,
    )

    clients = [
        Client(mac="00:11:22:33:44:50", hostname="vault-nas", ip="10.0.0.50", wired=True, switch_mac=SW_A, switch_port=20, vlan=1),
        Client(mac="00:11:22:33:44:51", hostname="studio-mac", ip="10.0.0.51", wired=True, switch_mac=SW_A, switch_port=21, vlan=1),
        Client(mac="00:11:22:33:44:52", hostname="printer-hall", ip="10.0.20.20", wired=True, switch_mac=SW_B, switch_port=4, vlan=20),
        Client(mac="00:11:22:33:44:53", hostname="cam-front", ip="10.0.20.21", wired=True, switch_mac=SW_FLEX, switch_port=2, vlan=20),
        Client(mac="00:11:22:33:44:60", hostname="iphone-jane", ip="10.0.0.60", wired=False, ap_mac=AP1, essid="Home", signal=-47, vlan=1),
        Client(mac="00:11:22:33:44:61", hostname="ipad-kitchen", ip="10.0.0.61", wired=False, ap_mac=AP1, essid="Home", signal=-56, vlan=1),
        Client(mac="00:11:22:33:44:62", hostname="tv-living", ip="10.0.0.62", wired=False, ap_mac=AP2, essid="Home", signal=-52, vlan=1),
        Client(mac="00:11:22:33:44:63", hostname="thermostat", ip="10.0.20.30", wired=False, ap_mac=AP2, essid="IoT", signal=-67, vlan=20),
        Client(mac="00:11:22:33:44:64", hostname="roborock", ip="10.0.20.31", wired=False, ap_mac=AP3, essid="IoT", signal=-71, vlan=20),
        Client(mac="00:11:22:33:44:65", hostname="guest-laptop", ip="10.0.30.40", wired=False, ap_mac=AP4, essid="Guest", signal=-61, vlan=30),
    ]

    return Snapshot(
        site="default",
        site_name="Default (Demo)",
        devices=[udm, switch_a, switch_b, flex, ap1, ap2, ap3, ap4, pdu],
        clients=clients,
        networks=networks,
        wlans=wlans,
        firewall_rules=firewall_rules,
        health=health,
        generated_at=utcnow(),
        controller="demo://local",
        mode="demo",
        warnings=["Demo dataset - no controller was contacted."],
    )


def demo_branch_snapshot() -> Snapshot:
    """A smaller second demo site, so the site picker has something to show."""
    snapshot = demo_snapshot()
    keep = {UDM, SW_A, AP1, AP2}
    snapshot.devices = [dev for dev in snapshot.devices if dev.mac in keep]
    snapshot.clients = [
        client
        for client in snapshot.clients
        if (client.wired and client.switch_mac in keep)
        or (not client.wired and client.ap_mac in keep)
    ]
    snapshot.site = "branch"
    snapshot.site_name = "Branch (Demo)"
    snapshot.warnings = ["Demo branch dataset - no controller was contacted."]
    return snapshot


class DemoClient(ControllerClient):
    mode = "demo"

    async def sites(self) -> list[SiteInfo]:
        return [
            SiteInfo(id="default", name="Default (Demo)", kind="demo"),
            SiteInfo(id="branch", name="Branch (Demo)", kind="demo"),
        ]

    async def snapshot(self, site: str | None = None) -> Snapshot:
        wanted = (site or "").strip().lower()
        if wanted in ("branch", "branch (demo)"):
            return demo_branch_snapshot()
        return demo_snapshot()

    async def status(self) -> ControllerStatus:
        return ControllerStatus(
            mode=self.mode,
            authenticated=True,
            site="Default (Demo)",
            controller="demo://local",
            detail="Demo dataset",
        )

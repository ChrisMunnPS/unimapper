"""A realistic demo site so UniMapper runs before it ever touches a controller."""

from __future__ import annotations

from app import catalog
from app.controllers.base import ControllerClient, ControllerStatus
from app.models import Client, Device, LldpNeighbor, Network, Port, Snapshot, Uplink, utcnow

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
) -> list[Port]:
    up = up or set()
    poe = poe or set()
    sfp = sfp or set()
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
    )


def demo_snapshot() -> Snapshot:
    networks = [
        Network(id="net-default", name="Default", vlan=1, purpose="corporate", subnet="10.0.0.0/24"),
        Network(id="net-iot", name="IoT", vlan=20, purpose="corporate", subnet="10.0.20.0/24"),
        Network(id="net-guest", name="Guest", vlan=30, purpose="guest", subnet="10.0.30.0/24"),
    ]

    udm = _device(
        UDM,
        "UDM-Pro",
        "UDMPRO",
        "udm",
        "10.0.0.1",
        ports=_ports(9, up={1, 2, 9}, speed=2500),
        version="4.0.6",
        tags=["core"],
    )
    switch_a = _device(
        SW_A,
        "SW-Core",
        "USL24P",
        "usw",
        "10.0.0.2",
        ports=_ports(
            26,
            up={1, 5, 6, 7, 12, 13, 20, 21, 24, 25},
            poe={1, 5, 6, 7, 12},
            sfp={25, 26},
        ),
        uplink=Uplink(parent_mac=UDM, port_idx=1, remote_port=1, speed=2500, media="GE"),
        lldp=[
            LldpNeighbor(
                mac="aa:bb:cc:00:11:22",
                name="TP-Link TL-SG108",
                port="Port 8",
                local_port=24,
            )
        ],
        tags=["core", "rack"],
    )
    switch_b = _device(
        SW_B,
        "SW-Office",
        "USL8P",
        "usw",
        "10.0.0.3",
        ports=_ports(8, up={1, 3, 4}, poe={1, 3}, vlan=20, network_id="net-iot"),
        uplink=Uplink(parent_mac=UDM, port_idx=1, remote_port=2, speed=1000, media="GE"),
        tags=["office"],
    )
    flex = _device(
        SW_FLEX,
        "SW-Flex-Attic",
        "USWFLEX",
        "usw",
        "10.0.0.12",
        ports=_ports(5, up={1, 2}, poe={2}, vlan=20, network_id="net-iot"),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=12, speed=1000, media="GE"),
        tags=["attic"],
    )
    ap1 = _device(
        AP1,
        "AP-Lobby",
        "U6ENT",
        "uap",
        "10.0.0.4",
        ports=_ports(1, up={1}, speed=2500),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=5, speed=2500, media="GE"),
        tags=["lobby"],
    )
    ap2 = _device(
        AP2,
        "AP-Office",
        "U6PRO",
        "uap",
        "10.0.0.5",
        ports=_ports(1, up={1}),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=6, speed=1000, media="GE"),
        tags=["office"],
    )
    ap3 = _device(
        AP3,
        "AP-Attic",
        "U6MESH",
        "uap",
        "10.0.0.6",
        ports=_ports(1, up={1}),
        uplink=Uplink(parent_mac=SW_FLEX, port_idx=1, remote_port=2, speed=1000, media="GE"),
        tags=["attic"],
    )
    ap4 = _device(
        AP4,
        "AP-Guest",
        "U7PRO",
        "uap",
        "10.0.0.7",
        ports=_ports(1, up={1}, speed=2500),
        uplink=Uplink(parent_mac=SW_B, port_idx=1, remote_port=3, speed=1000, media="GE"),
        tags=["guest"],
    )
    pdu = _device(
        PDU,
        "PDU-Rack",
        "USPPDU",
        "usp",
        "10.0.0.8",
        ports=_ports(8, up={1, 2, 3, 4, 5}, vlan=1),
        uplink=Uplink(parent_mac=SW_A, port_idx=1, remote_port=13, speed=1000, media="GE"),
        tags=["rack"],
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
        generated_at=utcnow(),
        controller="demo://local",
        mode="demo",
        warnings=["Demo dataset - no controller was contacted."],
    )


class DemoClient(ControllerClient):
    mode = "demo"

    async def snapshot(self) -> Snapshot:
        return demo_snapshot()

    async def status(self) -> ControllerStatus:
        return ControllerStatus(
            mode=self.mode,
            authenticated=True,
            site="Default (Demo)",
            controller="demo://local",
            detail="Demo dataset",
        )

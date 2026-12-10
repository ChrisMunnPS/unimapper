"""Panel geometry shared by the graph builder and the draw.io emitter.

Keeping widths / port pitches in one place means edge anchors land exactly on
the drawn port ticks.
"""

from __future__ import annotations

SWITCH_HEIGHT = 46.0
SWITCH_PAD = 10.0
SWITCH_MAX_PITCH = 11.0
SWITCH_MAX_WIDTH = 560.0

GATEWAY_WIDTH = 240.0
GATEWAY_HEIGHT = 58.0
GATEWAY_PAD = 18.0
GATEWAY_LAN_PORTS = 8
GATEWAY_WAN_X = 10.0
GATEWAY_WAN_WIDTH = 34.0
GATEWAY_WAN_HEIGHT = 9.0

AP_SIZE = 64.0
PDU_WIDTH = 180.0
PDU_HEIGHT = 46.0
PDU_PAD = 18.0
PDU_OUTLETS = 8
CLIENT_WIDTH = 124.0
CLIENT_HEIGHT = 32.0
UNMANAGED_WIDTH = 120.0
UNMANAGED_HEIGHT = 40.0
INTERNET_WIDTH = 130.0
INTERNET_HEIGHT = 62.0
OTHER_WIDTH = 148.0
OTHER_HEIGHT = 44.0
NVR_WIDTH = 150.0
NVR_HEIGHT = 46.0


def switch_metrics(port_count: int) -> dict[str, float]:
    n = max(1, min(48, int(port_count or 8)))
    pitch = min(SWITCH_MAX_PITCH, (SWITCH_MAX_WIDTH - 2 * SWITCH_PAD) / n)
    width = max(96.0, 2 * SWITCH_PAD + n * pitch)
    return {"width": width, "height": SWITCH_HEIGHT, "pitch": pitch, "pad": SWITCH_PAD, "ports": n}


def gateway_metrics() -> dict[str, float]:
    pitch = (GATEWAY_WIDTH - 2 * GATEWAY_PAD) / GATEWAY_LAN_PORTS
    return {
        "width": GATEWAY_WIDTH,
        "height": GATEWAY_HEIGHT,
        "pitch": pitch,
        "pad": GATEWAY_PAD,
        "ports": GATEWAY_LAN_PORTS,
    }


def switch_port_x(idx_1_based: int, n: int) -> float:
    """Left offset of a 1-based port inside a switch panel."""
    m = switch_metrics(n)
    i = max(1, min(int(idx_1_based), int(m["ports"])))
    return m["pad"] + (i - 1) * m["pitch"]


def gateway_port_x(idx_1_based: int) -> float:
    m = gateway_metrics()
    i = max(1, min(int(idx_1_based), GATEWAY_LAN_PORTS))
    return m["pad"] + (i - 1) * m["pitch"]


def pdu_outlet_x(idx_1_based: int) -> float:
    pitch = (PDU_WIDTH - 2 * PDU_PAD) / PDU_OUTLETS
    i = max(1, min(int(idx_1_based), PDU_OUTLETS))
    return PDU_PAD + (i - 1) * pitch


def port_fraction(kind: str, width: float, port_count: int, idx: int | None) -> float:
    """Fractional x position (0..1) of a port on the bottom edge."""
    if not idx or width <= 0:
        return 0.5
    if kind == "switch":
        n = max(1, min(48, int(port_count or 8)))
        m = switch_metrics(n)
        tick = max(4.0, m["pitch"] - 3.0)
        left = m["pad"] + (max(1, min(idx, n)) - 1) * m["pitch"]
        return _clamp((left + tick / 2) / width)
    if kind == "gateway":
        m = gateway_metrics()
        i = max(1, min(idx, GATEWAY_LAN_PORTS))
        centre = m["pad"] + (i - 0.5) * m["pitch"]
        return _clamp(centre / width)
    return 0.5


def _clamp(value: float, low: float = 0.04, high: float = 0.96) -> float:
    return max(low, min(high, value))


def speed_label(mbps: int | None) -> str:
    if not mbps:
        return ""
    if mbps >= 100000:
        return f"{mbps // 1000}T"
    if mbps >= 1000:
        value = mbps / 1000
        return f"{value:g}G"
    return f"{mbps}M"


def port_fill(up: bool, media: str = "", poe: bool = False) -> str:
    if not up:
        return "#94a3b8"
    if "SFP" in (media or "").upper() or "FIBER" in (media or "").upper():
        return "#8b5cf6"
    if poe:
        return "#f59e0b"
    return "#22c55e"


# Port-role overlays. Keeping the colours and predicates here means the
# draw.io export, the SVG preview and the legend cannot drift apart.
TRUNK_COLOUR = "#2563eb"
LAG_COLOUR = "#0f766e"
BLOCKED_COLOUR = "#dc2626"
DISABLED_COLOUR = "#64748b"
DISABLED_FILL = "#cbd5e1"
VLAN_COLOURS = (
    "#0ea5e9",
    "#f59e0b",
    "#ec4899",
    "#8b5cf6",
    "#22c55e",
    "#a21caf",
    "#0284c7",
    "#eab308",
    "#6366f1",
    "#84cc16",
    "#06b6d4",
    "#d946ef",
)


def vlan_colour(vlan: int | None) -> str:
    if vlan is None:
        return DISABLED_COLOUR
    if int(vlan) == 1:
        return DISABLED_COLOUR
    return VLAN_COLOURS[int(vlan) % len(VLAN_COLOURS)]


def is_trunk(port) -> bool:
    return bool(getattr(port, "tagged_vlans", None))


def is_lag(port) -> bool:
    return bool(getattr(port, "lag", ""))


def is_blocked(port) -> bool:
    return str(getattr(port, "stp_state", "") or "").lower() in ("blocking", "discarding")


def is_disabled(port) -> bool:
    return bool(getattr(port, "disabled", False))


def port_role_counts(ports) -> dict:
    counts = {"trunk": 0, "lag": 0, "blocked": 0, "disabled": 0}
    vlans: set[int] = set()
    for port in ports or []:
        if is_trunk(port):
            counts["trunk"] += 1
        if is_lag(port):
            counts["lag"] += 1
        if is_blocked(port):
            counts["blocked"] += 1
        if is_disabled(port):
            counts["disabled"] += 1
        vlan = getattr(port, "vlan", None)
        if vlan is not None:
            vlans.add(int(vlan))
        for tagged in getattr(port, "tagged_vlans", []) or []:
            vlans.add(int(tagged))
    counts["vlans"] = sorted(vlans)
    return counts

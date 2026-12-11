"""Controller health helpers shared by the API and the site report.

The controller splits WAN information across health items: the `www` item
usually carries the address and ISP, while `wan` carries latency, throughput and
uptime. The sidebar wants one compact record, so these helpers merge them.
"""

from __future__ import annotations

from typing import Any, Optional

from app.models import HealthItem, Snapshot

_WAN_NAMES = ("wan", "www", "internet")


def tone(status: str) -> str:
    """Map a controller status string onto the UI's badge classes."""
    value = (status or "").strip().lower()
    if value in ("ok", "up", "connected", "good", "online"):
        return "ok"
    if value in ("warn", "warning", "degraded"):
        return "warn"
    if value:
        return "error"
    return "muted"


def wan_items(snapshot: Snapshot) -> list[HealthItem]:
    """WAN-ish health items, most specific first."""
    items = list(snapshot.health or [])
    ranked: list[HealthItem] = []
    for wanted in _WAN_NAMES:
        for item in items:
            if item.name.strip().lower() == wanted and item not in ranked:
                ranked.append(item)
    for item in items:
        if (item.wan_ip or item.isp) and item not in ranked:
            ranked.append(item)
    return ranked


def _first(items: list[HealthItem], attr: str) -> Optional[Any]:
    for item in items:
        value = getattr(item, attr, None)
        if value not in (None, ""):
            return value
    return None


def wan_summary(snapshot: Snapshot) -> dict[str, Any]:
    """One WAN record for the sidebar, or ``{}`` when no health was reported."""
    items = wan_items(snapshot)
    if not items:
        return {}

    status_item = next((item for item in items if tone(item.status) != "muted"), items[0])
    return {
        "name": status_item.name or "WAN",
        "status": status_item.status,
        "tone": tone(status_item.status),
        "isp": _first(items, "isp") or "",
        "ip": _first(items, "wan_ip") or "",
        "latency": _first(items, "latency"),
        "down": _first(items, "down"),
        "up": _first(items, "up"),
        "uptime": _first(items, "uptime") or 0,
        "detail": _first(items, "detail") or "",
    }

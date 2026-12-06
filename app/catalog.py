"""Device catalog: maps UniFi model codes to a family, label and panel hints.

Unknown models fall back to the device ``type`` so a new SKU still draws.
Keep this list growing rather than hard-coding per-model branches.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_CATALOG_PATH = Path(__file__).with_name("catalog.json")

_TYPE_FAMILY = {
    "udm": "gateway",
    "ugw": "gateway",
    "uxg": "gateway",
    "usw": "switch",
    "uap": "ap",
    "usp": "pdu",
    "unvr": "nvr",
    "unas": "nvr",
}

_FAMILY_RANK = {
    "internet": 0,
    "gateway": 1,
    "switch": 2,
    "ap": 3,
    "pdu": 4,
    "nvr": 5,
    "unmanaged": 6,
    "client": 7,
    "other": 8,
}


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict]:
    try:
        raw = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k).upper(): v for k, v in raw.items()}


def lookup(model: str, device_type: str = "") -> dict:
    entry = catalog().get((model or "").upper())
    if entry:
        return entry
    family = _TYPE_FAMILY.get((device_type or "").lower(), "other")
    return {"family": family, "name": model or device_type or "UniFi device", "ports": 0}


def family_for(model: str, device_type: str = "") -> str:
    return lookup(model, device_type).get("family", "other")


def display_name(model: str, device_type: str = "") -> str:
    return lookup(model, device_type).get("name", model or device_type or "UniFi device")


def family_rank(kind: str) -> int:
    return _FAMILY_RANK.get(kind, 99)

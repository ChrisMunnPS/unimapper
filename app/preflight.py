"""Connection preflight: a plain-language checklist for a controller.

Operators hit the same first-run problems over and over: the console is on an
older UniFi OS that rejects local API keys, TLS is self-signed, the account can
see no sites, or a 2FA prompt is waiting. This module turns the pieces the
registry already knows into one checklist with the exact next step.
"""

from __future__ import annotations

from typing import Any, Optional

from app.controllers.base import ControllerStatus, SiteInfo
from app.models import Snapshot


def _check(
    check_id: str,
    title: str,
    status: str,
    detail: str,
    hint: str = "",
) -> dict[str, str]:
    return {
        "id": check_id,
        "title": title,
        "status": status,
        "detail": detail,
        "hint": hint,
    }


def _url_scheme(url: str) -> str:
    text = (url or "").strip().lower()
    if text.startswith("http://"):
        return "http"
    if text.startswith("https://"):
        return "https"
    return ""


def assess(
    *,
    controller: Any,
    status: Optional[ControllerStatus],
    sites: list[SiteInfo],
    sites_error: str = "",
    snapshot: Optional[Snapshot] = None,
    snapshot_error: str = "",
    allow_insecure_tls: bool = False,
    icon_count: int = 0,
    login_available: bool = False,
) -> dict[str, Any]:
    """Build the preflight response for one controller + site."""
    mode = (getattr(status, "mode", "") or getattr(controller, "auth_mode", "") or "demo").lower()
    name = getattr(controller, "name", "Controller")
    url = getattr(controller, "url", "")

    checks: list[dict[str, str]] = []

    if mode == "demo":
        checks.append(
            _check(
                "mode",
                "Data source",
                "ok",
                "Demo data, no controller connection required.",
                "Set AUTH_MODE=local (or apikey) and CONTROLLER_URL to connect real hardware.",
            )
        )
    else:
        checks.append(
            _check(
                "mode",
                "Authentication mode",
                "ok",
                {
                    "local": "Local UniFi OS account",
                    "apikey": "Network integration API key",
                }.get(mode, mode),
                (
                    "API keys require UniFi OS 4.x and Network 9.0.114 or newer."
                    if mode == "apikey"
                    else "Use a local read-only administrator on the console."
                ),
            )
        )

    if mode == "demo":
        checks.append(_check("auth", "Session", "ok", "Demo data is always available."))
    elif mode == "apikey":
        checks.append(
            _check(
                "auth",
                "API key",
                "ok" if (status is None or status.authenticated) else "error",
                "API key loaded." if status is None or status.authenticated else "The key was rejected.",
                "Create a local Network API key under UniFi OS Settings → Control Plane → Integrations.",
            )
        )
    else:
        authenticated = bool(status and status.authenticated)
        checks.append(
            _check(
                "auth",
                "Session",
                "ok" if authenticated else "warn",
                "Signed in to the controller."
                if authenticated
                else "No controller session yet; UniMapper will ask you to sign in.",
                "" if authenticated else "Use Sign in, or configure UNIFI_USERNAME and UNIFI_PASSWORD.",
            )
        )

    scheme = _url_scheme(url)
    if mode != "demo":
        if scheme == "http":
            checks.append(
                _check(
                    "tls",
                    "Transport",
                    "warn",
                    "The controller URL uses plain HTTP.",
                    "Use https:// for the console; credentials and sessions cross the network.",
                )
            )
        elif allow_insecure_tls:
            checks.append(
                _check(
                    "tls",
                    "TLS verification",
                    "warn",
                    "ALLOW_INSECURE_TLS is on, so the self-signed console certificate is accepted.",
                    "This is common on a LAN. Install a trusted certificate before exposing the console.",
                )
            )
        else:
            checks.append(
                _check(
                    "tls",
                    "Transport",
                    "ok",
                    "HTTPS with certificate verification.",
                )
            )

    if sites_error:
        checks.append(
            _check(
                "sites",
                "Sites",
                "error",
                sites_error,
                "Check the controller URL and that the account can read Network sites.",
            )
        )
    elif sites:
        checks.append(
            _check(
                "sites",
                "Sites",
                "ok",
                f"{len(sites)} site{'s' if len(sites) != 1 else ''} visible: "
                + ", ".join(site.name for site in sites[:6])
                + ("…" if len(sites) > 6 else ""),
            )
        )
    else:
        checks.append(
            _check(
                "sites",
                "Sites",
                "warn" if mode == "demo" else "error",
                "No sites were returned.",
                "Confirm the account is assigned to at least one Network site.",
            )
        )

    if snapshot_error:
        detail = "Sign in to the controller to read the site." if snapshot_error == "auth_required" else snapshot_error
        checks.append(
            _check(
                "inventory",
                "Inventory",
                "warn" if snapshot_error == "auth_required" else "error",
                detail,
                "A read-only local administrator is enough for inventory and reports.",
            )
        )
    elif snapshot is not None:
        devices = len(snapshot.devices)
        clients = len(snapshot.clients)
        status_value = "ok" if devices else "warn"
        checks.append(
            _check(
                "inventory",
                "Inventory",
                status_value,
                f"{devices} device{'s' if devices != 1 else ''}, "
                f"{clients} client{'s' if clients != 1 else ''}, "
                f"{len(snapshot.networks)} network{'s' if len(snapshot.networks) != 1 else ''}.",
                "" if devices else "No adopted devices were returned for this site.",
            )
        )
        for warning in snapshot.warnings[:4]:
            checks.append(_check("warning", "Controller warning", "warn", warning))

    checks.append(
        _check(
            "artwork",
            "Device artwork",
            "ok" if icon_count else "info",
            f"{icon_count} icon{'s' if icon_count != 1 else ''} loaded."
            if icon_count
            else "No icon pack found; the diagram uses native shapes.",
            "" if icon_count else "Drop PNG/SVG files into DATA_DIR/icons for product artwork.",
        )
    )

    if login_available and mode == "local" and status and not status.authenticated:
        checks.append(
            _check(
                "next",
                "Next step",
                "info",
                "Sign in with a local UniFi account to continue.",
            )
        )

    ok = not any(check["status"] == "error" for check in checks)
    return {
        "ok": ok,
        "controller": {
            "id": getattr(controller, "id", ""),
            "name": name,
            "url": "demo://local" if mode == "demo" else url,
            "mode": mode,
        },
        "checks": checks,
        "sites": [{"id": site.id, "name": site.name} for site in sites],
        "sample": (
            {
                "devices": len(snapshot.devices),
                "clients": len(snapshot.clients),
                "networks": len(snapshot.networks),
                "wlans": len(snapshot.wlans),
                "online_devices": sum(1 for device in snapshot.devices if device.online),
            }
            if snapshot is not None
            else None
        ),
    }

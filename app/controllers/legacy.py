"""Legacy UniFi Network API adapter (works with self-hosted and UniFi OS).

The endpoints here are the private ones the web UI uses. They are the only
place that reliably exposes port tables, LLDP neighbours and uplink ports, so
this adapter owns topology collection. Login supports local accounts and TOTP;
sessions are encrypted at rest by :class:`app.store.Store`.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

import httpx

from app import __version__, collect, totp
from app.config import Settings
from app.controllers.base import (
    AuthRequired,
    ControllerClient,
    ControllerError,
    ControllerStatus,
    LoginResult,
    SiteInfo,
)
from app.models import Snapshot
from app.store import Store


class LegacyClient(ControllerClient):
    mode = "local"

    def __init__(self, settings: Settings, store: Store) -> None:
        self.base = settings.resolved_controller_url()
        if not self.base:
            raise ValueError("CONTROLLER_URL is required when AUTH_MODE=local.")
        self.site_pref = settings.unifi_site or "default"
        self.username = settings.unifi_username
        self.password = settings.unifi_password
        self.totp_secret = settings.unifi_totp_secret
        self.timeout = settings.request_timeout
        self.store = store
        self._client = httpx.AsyncClient(
            verify=not settings.allow_insecure_tls,
            follow_redirects=True,
            timeout=self.timeout,
            headers={"Accept": "application/json", "User-Agent": f"UniMapper/{__version__}"},
        )
        self._prefix: str | None = None
        self._pending: Optional[tuple[str, str]] = None
        self._session_key = f"session:{self.base}"
        self._load_session()

    # -- session persistence -------------------------------------------------
    def _load_session(self) -> None:
        data = self.store.get_secret_json(self._session_key) or {}
        cookies = data.get("cookies") or {}
        if cookies:
            self._client.cookies.update(cookies)

    def _save_session(self) -> None:
        self.store.set_secret_json(
            self._session_key,
            {"cookies": dict(self._client.cookies), "saved_at": _now()},
        )

    def _has_session(self) -> bool:
        return bool(dict(self._client.cookies))

    # -- discovery / login ---------------------------------------------------
    async def _detect_prefix(self) -> None:
        if self._prefix is not None:
            return
        for prefix in ("/proxy/network", ""):
            try:
                response = await self._client.get(self.base + prefix + "/api/self/sites")
            except httpx.HTTPError as exc:
                raise ControllerError(f"Cannot reach {self.base}: {exc}") from exc
            if response.status_code in (200, 401, 403):
                self._prefix = prefix
                return
        raise ControllerError(
            f"{self.base} does not look like a UniFi Network controller "
            "(no /api/self/sites endpoint)."
        )

    async def login(self, username: str, password: str, token: str | None = None) -> LoginResult:
        await self._detect_prefix()
        paths = ["/api/auth/login"] if self._prefix else ["/api/login", "/api/auth/login"]
        payload: dict[str, Any] = {
            "username": username,
            "password": password,
            "remember": True,
            "rememberMe": True,
        }
        if token:
            payload["token"] = token
        last_error = ""
        for path in paths:
            try:
                response = await self._client.post(self.base + path, json=payload)
            except httpx.HTTPError as exc:
                raise ControllerError(f"Login request failed: {exc}") from exc
            if response.status_code == 404:
                continue
            data = _json_or_empty(response)
            if response.status_code in (200, 201) and not _needs_totp(data):
                meta = data.get("meta") if isinstance(data, dict) else None
                if isinstance(meta, dict) and meta.get("rc") not in (None, "ok"):
                    last_error = str(meta.get("msg") or "Login failed")
                    continue
                if not self._has_session():
                    last_error = "Login succeeded but the controller returned no session cookie."
                    continue
                self._pending = None
                self._save_session()
                return LoginResult("ok")
            if token is None and (_needs_totp(data) or (response.status_code in (401, 499) and _mentions_totp(response))):
                self._pending = (username, password)
                return LoginResult("totp_required", "Enter the 6-digit code from your authenticator app.")
            last_error = str(
                (data.get("message") if isinstance(data, dict) else "")
                or (data.get("msg") if isinstance(data, dict) else "")
                or f"HTTP {response.status_code}"
            )
        return LoginResult("failed", last_error or "Login failed.")

    async def submit_totp(self, code: str) -> LoginResult:
        code = totp.normalise(code)
        if not self._pending:
            return LoginResult("failed", "No login is in progress. Start again with username and password.")
        username, password = self._pending
        return await self.login(username, password, token=code)

    async def _ensure_session(self) -> None:
        if self._has_session():
            return
        if self.username and self.password:
            result = await self.login(self.username, self.password)
            if result.status == "totp_required" and self.totp_secret:
                result = await self.submit_totp(totp.totp_now(self.totp_secret))
            if result.status != "ok":
                raise AuthRequired(result.message)
            return
        raise AuthRequired("Sign in with a local UniFi account.")

    # -- requests ------------------------------------------------------------
    async def _get(self, path: str) -> Any:
        await self._detect_prefix()
        try:
            response = await self._client.get(self.base + (self._prefix or "") + path)
        except httpx.HTTPError as exc:
            raise ControllerError(f"GET {path} failed: {exc}") from exc
        if response.status_code in (401, 403):
            raise AuthRequired("Session expired or not authorised.")
        if response.status_code >= 400:
            raise ControllerError(f"GET {path} returned HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise ControllerError(f"GET {path} returned a non-JSON response.") from exc

    async def _get_optional(self, path: str) -> Any:
        """Read a report-only endpoint; older controllers may not expose it.

        A 403 here usually means the signed-in account may read the inventory
        but not security configuration, so it is treated as "not available"
        instead of ending the session.
        """
        await self._detect_prefix()
        try:
            response = await self._client.get(self.base + (self._prefix or "") + path)
        except httpx.HTTPError:
            return {}
        if response.status_code == 401:
            raise AuthRequired("Session expired or not authorised.")
        if response.status_code >= 400:
            return {}
        try:
            return response.json()
        except ValueError:
            return {}

    async def sites(self) -> list[SiteInfo]:
        data = (await self._get("/api/self/sites")).get("data") or []
        infos: list[SiteInfo] = []
        for site in data:
            site_id = str(site.get("name") or "").strip()
            if not site_id:
                continue
            infos.append(
                SiteInfo(
                    id=site_id,
                    name=str(site.get("desc") or site_id),
                    kind="legacy",
                )
            )
        return infos

    async def _fetch_all(
        self,
        site: str | None = None,
    ) -> tuple[list, list, list, list, list, list, list, list, list, list, dict]:
        sites = (await self._get("/api/self/sites")).get("data") or []
        site = _pick_site(sites, site or self.site_pref)
        if not site:
            raise ControllerError("No sites are visible to this account.")
        site_id = site.get("name") or "default"
        payloads = await asyncio.gather(
            self._get(f"/api/s/{site_id}/stat/device"),
            self._get(f"/api/s/{site_id}/stat/sta"),
            self._get(f"/api/s/{site_id}/rest/networkconf"),
            self._get_optional(f"/api/s/{site_id}/rest/wlanconf"),
            self._get_optional(f"/api/s/{site_id}/rest/firewallrule"),
            self._get_optional(f"/api/s/{site_id}/rest/firewallgroup"),
            self._get_optional(f"/api/s/{site_id}/rest/firewallzone"),
            self._get_optional(f"/api/s/{site_id}/rest/firewallpolicy"),
            self._get_optional(f"/api/s/{site_id}/stat/health"),
            self._get_optional(f"/api/s/{site_id}/rest/portconf"),
        )
        data = [
            payload.get("data") or [] if isinstance(payload, dict) else []
            for payload in payloads
        ]
        return (*data, site)

    async def snapshot(self, site: str | None = None) -> Snapshot:
        try:
            return await self._snapshot(site)
        except AuthRequired:
            # Expired cookie: clear and retry once (silently when credentials are configured).
            self._client.cookies.clear()
            await self._ensure_session()
            return await self._snapshot(site)

    async def _snapshot(self, site: str | None = None) -> Snapshot:
        await self._ensure_session()
        (
            devices_raw,
            clients_raw,
            networks_raw,
            wlans_raw,
            rules_raw,
            groups_raw,
            zones_raw,
            policies_raw,
            health_raw,
            portconf_raw,
            site,
        ) = await self._fetch_all(site)
        networks = collect.networks_from_legacy(networks_raw)
        net_by_id = {net.id: net for net in networks}
        portconf_names = collect.portconf_names_from_legacy(portconf_raw)
        devices = [
            collect.device_from_legacy(raw, net_by_id, portconf_names) for raw in devices_raw
        ]
        clients = [collect.client_from_legacy(raw, net_by_id) for raw in clients_raw]
        wlans = collect.wlans_from_legacy(wlans_raw, net_by_id)
        group_names = collect.firewall_groups_from_legacy(groups_raw)
        zone_names = collect.firewall_zones_from_legacy(zones_raw)
        firewall_rules = collect.firewall_rules_from_legacy(rules_raw, group_names)
        firewall_rules += collect.firewall_policies_from_legacy(policies_raw, zone_names)
        health = collect.health_from_legacy(health_raw)
        warnings: list[str] = []
        if not devices:
            warnings.append("The controller returned no adopted devices.")
        elif not any(dev.uplink and dev.uplink.parent_mac for dev in devices):
            warnings.append("No uplink data was returned; topology links may be missing.")
        site_name = str(site.get("desc") or site.get("name") or self.site_pref)
        return collect.build_snapshot(
            site=str(site.get("name") or "default"),
            site_name=site_name,
            devices=devices,
            clients=clients,
            networks=networks,
            wlans=wlans,
            firewall_rules=firewall_rules,
            health=health,
            controller=self.base,
            mode=self.mode,
            warnings=warnings,
        )

    async def status(self) -> ControllerStatus:
        return ControllerStatus(
            mode=self.mode,
            authenticated=self._has_session(),
            site=self.site_pref,
            controller=self.base,
            detail="Session loaded" if self._has_session() else "Login required",
        )

    async def close(self) -> None:
        await self._client.aclose()


def _json_or_empty(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return {}


def _needs_totp(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    for key, value in data.items():
        if "twofactor" in str(key).lower() and bool(value):
            return True
    return False


def _mentions_totp(response: httpx.Response) -> bool:
    text = (response.text or "").lower()
    return any(word in text for word in ("2fa", "two-factor", "two factor", "totp", "mfa"))


def _pick_site(sites: list[dict], preferred: str) -> Optional[dict]:
    if not sites:
        return None
    wanted = (preferred or "").strip().lower()
    for site in sites:
        values = {str(site.get("name") or "").lower(), str(site.get("desc") or "").lower(), str(site.get("_id") or "").lower()}
        if wanted and wanted in values:
            return site
    for site in sites:
        if str(site.get("name") or "").lower() == "default":
            return site
    return sites[0]


def _now() -> float:
    import time

    return time.time()

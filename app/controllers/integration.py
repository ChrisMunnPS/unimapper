"""Official UniFi Network integration API adapter (API key auth).

Coverage varies by Network version. When the payload exposes interfaces/uplinks
we map them; otherwise the diagram is inventory-only and a warning is shown.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app import __version__, collect
from app.config import Settings
from app.controllers.base import (
    ControllerClient,
    ControllerError,
    ControllerStatus,
    SiteInfo,
)
from app.models import Network, Snapshot


class IntegrationClient(ControllerClient):
    mode = "apikey"

    def __init__(self, settings: Settings, _store: Any = None) -> None:
        self.base = settings.resolved_controller_url()
        if not self.base:
            raise ValueError("CONTROLLER_URL is required when AUTH_MODE=apikey.")
        if not settings.unifi_api_key:
            raise ValueError("UNIFI_API_KEY is required when AUTH_MODE=apikey.")
        self.site_pref = settings.unifi_site or "default"
        self._sites: list[SiteInfo] | None = None
        self._client = httpx.AsyncClient(
            verify=not settings.allow_insecure_tls,
            follow_redirects=True,
            timeout=settings.request_timeout,
            headers={
                "Accept": "application/json",
                "X-API-KEY": settings.unifi_api_key,
                "User-Agent": f"UniMapper/{__version__}",
            },
        )

    @property
    def _api(self) -> str:
        return self.base + "/proxy/network/integration/v1"

    async def _get(self, path: str, params: dict | None = None) -> Any:
        try:
            response = await self._client.get(self._api + path, params=params)
        except httpx.HTTPError as exc:
            raise ControllerError(f"GET {path} failed: {exc}") from exc
        if response.status_code == 401:
            raise ControllerError(
                "The API key was rejected. Check that it is a local Network key "
                "(UniFi OS 4.x with Network 9.0.114 or newer)."
            )
        if response.status_code >= 400:
            raise ControllerError(f"GET {path} returned HTTP {response.status_code}.")
        return response.json()

    async def _list(self, path: str) -> list[dict]:
        items: list[dict] = []
        offset = 0
        limit = 200
        while True:
            payload = await self._get(path, {"offset": offset, "limit": limit})
            batch = payload.get("data") if isinstance(payload, dict) else payload
            batch = batch or []
            items.extend(batch)
            total = payload.get("totalCount") if isinstance(payload, dict) else None
            offset += len(batch)
            if not batch or (total is not None and offset >= int(total)) or len(batch) < limit:
                break
            if offset > 5000:
                break
        return items

    async def _legacy_get(self, path: str) -> Any:
        """Read the private Network API with the same X-API-KEY.

        Recent Network versions accept API keys on the legacy endpoints too,
        which gives us port tables, uplinks, LLDP and PoE without a password
        (and without disabling 2FA on the controller).
        """
        for prefix in ("/proxy/network", ""):
            try:
                response = await self._client.get(self.base + prefix + path)
            except httpx.HTTPError:
                continue
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError:
                    return None
            if response.status_code not in (401, 403, 404):
                return None
        return None

    async def _legacy_snapshot(self, info: SiteInfo) -> Snapshot | None:
        site_id = info.id
        payloads = await asyncio.gather(
            self._legacy_get(f"/api/s/{site_id}/stat/device"),
            self._legacy_get(f"/api/s/{site_id}/stat/sta"),
            self._legacy_get(f"/api/s/{site_id}/rest/networkconf"),
            self._legacy_get(f"/api/s/{site_id}/rest/wlanconf"),
            self._legacy_get(f"/api/s/{site_id}/rest/firewallrule"),
            self._legacy_get(f"/api/s/{site_id}/rest/firewallgroup"),
            self._legacy_get(f"/api/s/{site_id}/rest/firewallzone"),
            self._legacy_get(f"/api/s/{site_id}/rest/firewallpolicy"),
            self._legacy_get(f"/api/s/{site_id}/stat/health"),
            self._legacy_get(f"/api/s/{site_id}/rest/portconf"),
        )
        devices_payload, clients_payload = payloads[0], payloads[1]
        if not isinstance(devices_payload, dict) or not isinstance(clients_payload, dict):
            return None
        devices_raw = devices_payload.get("data") or []
        clients_raw = clients_payload.get("data") or []
        extra = [
            payload.get("data") if isinstance(payload, dict) else []
            for payload in payloads[2:]
        ]
        (
            networks_raw,
            wlans_raw,
            rules_raw,
            groups_raw,
            zones_raw,
            policies_raw,
            health_raw,
            portconf_raw,
        ) = extra
        networks = collect.networks_from_legacy(networks_raw or [])
        net_by_id = {net.id: net for net in networks}
        portconf_names = collect.portconf_names_from_legacy(portconf_raw or [])
        devices = [
            collect.device_from_legacy(raw, net_by_id, portconf_names) for raw in devices_raw
        ]
        clients = [collect.client_from_legacy(raw, net_by_id) for raw in clients_raw]
        wlans = collect.wlans_from_legacy(wlans_raw or [], net_by_id)
        group_names = collect.firewall_groups_from_legacy(groups_raw or [])
        zone_names = collect.firewall_zones_from_legacy(zones_raw or [])
        firewall_rules = collect.firewall_rules_from_legacy(rules_raw or [], group_names)
        firewall_rules += collect.firewall_policies_from_legacy(policies_raw or [], zone_names)
        health = collect.health_from_legacy(health_raw or [])
        warnings: list[str] = []
        if not devices:
            warnings.append("The controller returned no adopted devices.")
        elif not any(dev.uplink and dev.uplink.parent_mac for dev in devices):
            warnings.append("No uplink data was returned; topology links may be missing.")
        return collect.build_snapshot(
            site=info.id,
            site_name=info.name or info.id,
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

    async def _official_sites(self) -> list[SiteInfo]:
        try:
            rows = await self._list("/sites")
        except ControllerError:
            return []
        infos: list[SiteInfo] = []
        for row in rows:
            site_id = str(row.get("id") or row.get("name") or "").strip()
            if not site_id:
                continue
            infos.append(
                SiteInfo(
                    id=site_id,
                    name=str(row.get("name") or site_id),
                    kind="integration",
                )
            )
        return infos

    async def sites(self) -> list[SiteInfo]:
        if self._sites is not None:
            return self._sites
        try:
            payload = await self._legacy_get("/api/self/sites")
        except ControllerError:
            payload = None
        rows = payload.get("data") if isinstance(payload, dict) else None
        if rows:
            self._sites = [
                SiteInfo(
                    id=str(row.get("name")),
                    name=str(row.get("desc") or row.get("name")),
                    kind="legacy",
                )
                for row in rows
                if row.get("name")
            ]
        else:
            self._sites = await self._official_sites()
        return self._sites

    async def _resolve_site(self, site: str | None) -> SiteInfo:
        infos = await self.sites()
        if not infos:
            raise ControllerError("No sites are visible to this API key.")
        wanted = (site or self.site_pref or "").strip().lower()
        if wanted:
            for info in infos:
                if wanted in (info.id.lower(), info.name.lower()):
                    return info
        return infos[0]

    async def snapshot(self, site: str | None = None) -> Snapshot:
        info = await self._resolve_site(site)
        if info.kind != "integration":
            legacy = await self._legacy_snapshot(info)
            if legacy is not None:
                return legacy
            match = next(
                (
                    candidate
                    for candidate in await self._official_sites()
                    if candidate.id.lower() == info.id.lower()
                    or candidate.name.lower() == info.name.lower()
                ),
                None,
            )
            if match is None:
                raise ControllerError(
                    f"The controller did not return topology for site {info.name!r}."
                )
            info = match
        site_id = info.id
        devices_raw = await self._list(f"/sites/{site_id}/devices")
        clients_raw = await self._list(f"/sites/{site_id}/clients")
        devices = [collect.device_from_integration(raw) for raw in devices_raw]
        clients = [collect.client_from_integration(raw) for raw in clients_raw]
        networks: list[Network] = []
        try:
            for raw in await self._list(f"/sites/{site_id}/networks"):
                networks.append(
                    Network(
                        id=str(raw.get("id") or ""),
                        name=str(raw.get("name") or "Network"),
                        vlan=collect.as_int(raw.get("vlan"), 0) or None,
                        purpose=str(raw.get("purpose") or ""),
                        subnet=str(raw.get("subnet") or ""),
                    )
                )
        except ControllerError:
            pass
        net_by_id = {net.id: net for net in networks}
        wlans = []
        for path in ("/sites/{site}/wifi", "/sites/{site}/wlans"):
            try:
                wlans = collect.wlans_from_integration(
                    await self._list(path.format(site=site_id)), net_by_id
                )
                break
            except ControllerError:
                continue
        firewall_rules = []
        for path in (
            "/sites/{site}/firewall/rules",
            "/sites/{site}/firewall/policies",
            "/sites/{site}/firewallrules",
        ):
            try:
                firewall_rules = collect.firewall_rules_from_integration(
                    await self._list(path.format(site=site_id))
                )
                break
            except ControllerError:
                continue

        warnings: list[str] = []
        if not devices:
            warnings.append("The integration API returned no devices.")
        elif not any(dev.uplink and dev.uplink.parent_mac for dev in devices):
            warnings.append(
                "The integration API returned no link/uplink data for this firmware. "
                "Use AUTH_MODE=local for full port-level topology."
            )
        return collect.build_snapshot(
            site=info.id,
            site_name=info.name or info.id,
            devices=devices,
            clients=clients,
            networks=networks,
            wlans=wlans,
            firewall_rules=firewall_rules,
            controller=self.base,
            mode=self.mode,
            warnings=warnings,
        )

    async def status(self) -> ControllerStatus:
        return ControllerStatus(
            mode=self.mode,
            authenticated=True,
            site=self.site_pref,
            controller=self.base,
            detail="API key configured",
        )

    async def close(self) -> None:
        await self._client.aclose()

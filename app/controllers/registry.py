"""Multiple UniFi controllers, each with one or more sites.

A single ``CONTROLLER_URL`` in ``.env`` still works exactly as before (it is
treated as one controller called ``default``). To watch several consoles, drop a
``controllers.json`` next to the database (``DATA_DIR/controllers.json``, or set
``CONTROLLERS_FILE``)::

    {
      "default": "home",
      "controllers": [
        {
          "id": "home",
          "name": "Home",
          "url": "https://192.168.1.1",
          "auth_mode": "apikey",
          "api_key_env": "HOME_UNIFI_API_KEY",
          "allow_insecure_tls": true
        },
        {
          "id": "office",
          "name": "Office",
          "url": "https://10.0.0.1",
          "auth_mode": "local",
          "username_env": "OFFICE_UNIFI_USER",
          "password_env": "OFFICE_UNIFI_PASS"
        }
      ]
    }

Secrets can be written inline, but ``*_env`` fields keep them out of the file.
The file lives in the mounted data volume, which is not part of the repository.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.config import Settings
from app.controllers.base import ControllerClient
from app.controllers.factory import build_controller
from app.store import Store

_ID_RE = re.compile(r"[^a-z0-9]+")
# Built-in demo scope used by the guest/guest account. It never resolves to a
# configured controller, so guest sessions cannot read real inventory.
GUEST_CONTROLLER_ID = "guest-demo"
GUEST_CONTROLLER_NAME = "Guest demo"


class ControllerConfigError(RuntimeError):
    """The controllers file is unreadable or describes an invalid controller."""


@dataclass
class ControllerConfig:
    id: str
    name: str
    url: str = ""
    auth_mode: str = "demo"
    site: str = ""
    api_key: str = ""
    username: str = ""
    password: str = ""
    totp_secret: str = ""
    allow_insecure_tls: bool = False
    sites: list[str] = field(default_factory=list)

    def settings_for(self, settings: Settings) -> Settings:
        """A per-controller copy of the global settings."""
        return settings.model_copy(
            update={
                "auth_mode": self.auth_mode,
                "controller_url": self.url,
                "unifi_site": self.site or "default",
                "unifi_api_key": self.api_key,
                "unifi_username": self.username,
                "unifi_password": self.password,
                "unifi_totp_secret": self.totp_secret,
                "allow_insecure_tls": self.allow_insecure_tls,
            }
        )


def _slug(value: str, fallback: str) -> str:
    slug = _ID_RE.sub("-", (value or "").strip().lower()).strip("-")
    return slug or fallback


def _display_url(url: str) -> str:
    """Drop any embedded credentials before showing a URL in the UI."""
    value = (url or "").strip()
    if not value:
        return ""
    try:
        parts = urlsplit(value if "://" in value else "https://" + value)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        return ""


def _secret(entry: dict[str, Any], key: str, default: str = "") -> str:
    """Read ``key`` or ``key_env`` from a controller entry."""
    inline = entry.get(key)
    if inline not in (None, ""):
        return str(inline)
    env_name = str(entry.get(f"{key}_env") or "").strip()
    if env_name:
        value = os.environ.get(env_name)
        if value is None:
            raise ControllerConfigError(
                f"Controller {entry.get('name') or entry.get('id') or '?'} references "
                f"{env_name} for {key}, but that environment variable is not set."
            )
        return value
    return default


def _controller(entry: dict[str, Any], index: int, settings: Settings) -> ControllerConfig:
    if not isinstance(entry, dict):
        raise ControllerConfigError(f"Controller #{index + 1} must be an object.")
    name = str(entry.get("name") or entry.get("id") or f"Controller {index + 1}").strip()
    raw_id = str(entry.get("id") or "").strip() or _slug(name, f"controller-{index + 1}")
    controller_id = _slug(raw_id, f"controller-{index + 1}")
    if controller_id == GUEST_CONTROLLER_ID:
        raise ControllerConfigError(
            f"Controller id {GUEST_CONTROLLER_ID!r} is reserved for the guest demo."
        )
    api_key = _secret(entry, "api_key")
    username = _secret(entry, "username")
    password = _secret(entry, "password")
    totp_secret = _secret(entry, "totp_secret")
    auth_mode = str(entry.get("auth_mode") or "").strip().lower()
    if not auth_mode:
        if api_key:
            auth_mode = "apikey"
        elif username:
            auth_mode = "local"
        else:
            auth_mode = (settings.auth_mode or "demo").strip().lower()
    if auth_mode not in ("demo", "local", "apikey"):
        raise ControllerConfigError(
            f"Controller {name!r} has auth_mode {auth_mode!r}; use demo, local or apikey."
        )
    url = str(entry.get("url") or "").strip()
    if auth_mode != "demo" and not url:
        raise ControllerConfigError(f"Controller {name!r} needs a url.")
    sites = entry.get("sites") or []
    if not isinstance(sites, list):
        raise ControllerConfigError(f"Controller {name!r}: sites must be a list.")
    return ControllerConfig(
        id=controller_id,
        name=name,
        url=url,
        auth_mode=auth_mode,
        site=str(entry.get("site") or "").strip(),
        api_key=api_key,
        username=username,
        password=password,
        totp_secret=totp_secret,
        allow_insecure_tls=bool(
            entry.get("allow_insecure_tls", settings.allow_insecure_tls)
        ),
        sites=[str(item) for item in sites if str(item).strip()],
    )


def _from_settings(settings: Settings) -> ControllerConfig:
    """The pre-multi-controller configuration, preserved as one controller."""
    mode = (settings.auth_mode or "demo").strip().lower()
    if mode == "demo":
        name = "Demo"
    else:
        host = settings.resolved_controller_url().split("://")[-1].split("/")[0]
        name = host or "UniFi controller"
    return ControllerConfig(
        id="default",
        name=name,
        url=settings.controller_url,
        auth_mode=mode,
        site=settings.unifi_site or "",
        api_key=settings.unifi_api_key,
        username=settings.unifi_username,
        password=settings.unifi_password,
        totp_secret=settings.unifi_totp_secret,
        allow_insecure_tls=settings.allow_insecure_tls,
    )


def load_controllers(settings: Settings) -> tuple[list[ControllerConfig], str]:
    """Return the configured controllers and the default controller id."""
    path = settings.resolved_controllers_file()
    explicit = bool((settings.controllers_file or "").strip())
    if not path.exists():
        if explicit:
            raise ControllerConfigError(f"CONTROLLERS_FILE points at {path}, but it does not exist.")
        single = _from_settings(settings)
        return [single], single.id
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ControllerConfigError(f"Cannot read {path}: {exc}") from exc

    default = ""
    if isinstance(raw, dict):
        entries = raw.get("controllers")
        default = str(raw.get("default") or "")
    elif isinstance(raw, list):
        entries = raw
    else:
        entries = None
    if not isinstance(entries, list) or not entries:
        raise ControllerConfigError(f"{path} must contain a non-empty 'controllers' list.")

    controllers: list[ControllerConfig] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        config = _controller(entry, index, settings)
        if config.id in seen:
            raise ControllerConfigError(f"Duplicate controller id {config.id!r} in {path}.")
        seen.add(config.id)
        controllers.append(config)

    default_id = _slug(default, "") if default else ""
    if default_id not in seen:
        default_id = controllers[0].id
    return controllers, default_id


class ControllerRegistry:
    """Lazily creates one controller client per configured controller."""

    def __init__(
        self,
        settings: Settings,
        store: Store,
        controllers: list[ControllerConfig],
        default: str,
    ) -> None:
        self.settings = settings
        self.store = store
        for config in controllers:
            if config.id == GUEST_CONTROLLER_ID:
                raise ControllerConfigError(
                    f"Controller id {GUEST_CONTROLLER_ID!r} is reserved for the guest demo."
                )
        self.controllers = {config.id: config for config in controllers}
        self.default = default if default in self.controllers else controllers[0].id
        self._clients: dict[str, ControllerClient] = {}
        self._guest_client: ControllerClient | None = None

    def config(self, controller_id: str | None = None) -> ControllerConfig:
        key = (controller_id or "").strip() or self.default
        config = self.controllers.get(key)
        if config is None:
            raise ControllerConfigError(f"Unknown controller {key!r}.")
        return config

    def guest_config(self) -> ControllerConfig:
        return ControllerConfig(
            id=GUEST_CONTROLLER_ID,
            name=GUEST_CONTROLLER_NAME,
            auth_mode="demo",
            site="default",
        )

    def config_for(
        self, controller_id: str | None = None, *, guest: bool = False
    ) -> ControllerConfig:
        return self.guest_config() if guest else self.config(controller_id)

    def guest_client(self) -> ControllerClient:
        if self._guest_client is None:
            config = self.guest_config()
            self._guest_client = build_controller(
                config.settings_for(self.settings), self.store
            )
        return self._guest_client

    def client(self, controller_id: str | None = None) -> ControllerClient:
        config = self.config(controller_id)
        client = self._clients.get(config.id)
        if client is None:
            client = build_controller(config.settings_for(self.settings), self.store)
            self._clients[config.id] = client
        return client

    def client_for(
        self, controller_id: str | None = None, *, guest: bool = False
    ) -> ControllerClient:
        return self.guest_client() if guest else self.client(controller_id)

    def public(self, *, guest: bool = False) -> dict:
        if guest:
            config = self.guest_config()
            return {
                "default": config.id,
                "controllers": [
                    {
                        "id": config.id,
                        "name": config.name,
                        "url": "",
                        "mode": config.auth_mode,
                        "site": config.site,
                        "default": True,
                    }
                ],
            }
        return {
            "default": self.default,
            "controllers": [
                {
                    "id": config.id,
                    "name": config.name,
                    "url": _display_url(config.url),
                    "mode": config.auth_mode,
                    "site": config.site,
                    "default": config.id == self.default,
                }
                for config in self.controllers.values()
            ],
        }

    async def close(self) -> None:
        clients = list(self._clients.values())
        self._clients.clear()
        if self._guest_client is not None:
            clients.append(self._guest_client)
            self._guest_client = None
        for client in clients:
            await client.close()

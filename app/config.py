"""Application settings, loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "UniMapper"
    # Local-first default. Set HOST=0.0.0.0 only when you intend to expose it
    # on your LAN, and put HTTPS + authentication in front of it.
    host: str = "127.0.0.1"
    port: int = 8000
    data_dir: Path = Path("./data")
    # Optional operator-supplied device artwork. Empty means DATA_DIR/icons.
    # Files are embedded into .drawio exports and the SVG preview; nothing is
    # uploaded. UniMapper ships no vendor trademarks.
    icons_dir: Path | None = None
    icon_max_kb: int = 2048

    # Application login and saved versions. `local` uses the accounts in the
    # SQLite store; `off` disables app login (only safe on loopback).
    app_auth: str = "local"
    session_hours: int = 12
    session_max_days: int = 7
    cookie_secure: str = "auto"  # auto | true | false
    version_retention: int = 50  # per controller + site + filter scope
    max_version_mb: int = 8

    # Optional branding for reports and handover packs. No vendor artwork is
    # bundled; point REPORT_LOGO at an image you are licensed to use.
    report_company: str = ""
    report_prepared_by: str = ""
    report_logo: str = ""

    # UniFi controller authentication: demo | local | apikey
    auth_mode: str = "demo"
    controller_url: str = ""
    unifi_site: str = "default"
    # UniFi consoles normally use a self-signed certificate. Explicit opt-in
    # keeps a misconfigured deployment from silently disabling TLS checks.
    allow_insecure_tls: bool = False

    unifi_api_key: str = ""
    unifi_username: str = ""
    unifi_password: str = ""
    unifi_totp_secret: str = ""
    # Optional multi-controller file. Empty means DATA_DIR/controllers.json.
    controllers_file: str = ""

    # Download + SVG preview is the safe default: no topology leaves the host.
    # Set DRAWIO_EMBED=true with a local (or explicitly trusted) editor to edit
    # in place. Docker Compose enables the bundled local draw.io container.
    drawio_url: str = "http://localhost:8080"
    drawio_embed: bool = False

    secret_key: str = ""
    snapshot_ttl: int = 45
    request_timeout: int = 20

    # Optional keepalive pings. Proxmox LXC containers that are running but idle
    # can slip out of the controller's client list; one echo request reminds
    # the controller they are alive. Off by default and read-only against the
    # controller: nothing is saved back to it. Only wired IPv4 clients that the
    # controller currently marks offline are pinged.
    client_ping_enabled: bool = False
    client_ping_interval: int = 300  # seconds between cycles
    client_ping_timeout: int = 2  # seconds per echo request
    client_ping_limit: int = 200  # at most this many clients per cycle

    def resolved_controller_url(self) -> str:
        url = (self.controller_url or "").strip().rstrip("/")
        if url and "://" not in url:
            url = "https://" + url
        return url

    def resolved_icons_dir(self) -> Path:
        return Path(self.icons_dir) if self.icons_dir else Path(self.data_dir) / "icons"

    def resolved_controllers_file(self) -> Path:
        if (self.controllers_file or "").strip():
            return Path(self.controllers_file)
        return Path(self.data_dir) / "controllers.json"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

"""Application settings, loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "UniMapper"
    host: str = "0.0.0.0"
    port: int = 8000
    data_dir: Path = Path("./data")

    # demo | local | apikey
    auth_mode: str = "demo"
    controller_url: str = ""
    unifi_site: str = "default"
    allow_insecure_tls: bool = True

    unifi_api_key: str = ""
    unifi_username: str = ""
    unifi_password: str = ""
    unifi_totp_secret: str = ""

    drawio_url: str = "https://embed.diagrams.net"
    drawio_embed: bool = True

    secret_key: str = ""
    snapshot_ttl: int = 45
    request_timeout: int = 20

    def resolved_controller_url(self) -> str:
        url = (self.controller_url or "").strip().rstrip("/")
        if url and "://" not in url:
            url = "https://" + url
        return url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

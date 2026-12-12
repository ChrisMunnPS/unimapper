"""Controller client protocol and shared result types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.models import Snapshot


class ControllerError(RuntimeError):
    """Controller unreachable or returned an unusable response."""


class AuthRequired(RuntimeError):
    """A local session is missing, expired, or blocked by 2FA."""


@dataclass
class LoginResult:
    status: str  # ok | totp_required | failed
    message: str = ""


@dataclass
class ControllerStatus:
    mode: str
    authenticated: bool
    site: str = ""
    controller: str = ""
    detail: str = ""


@dataclass
class SiteInfo:
    """A UniFi site as exposed by a controller.

    ``id`` is the stable key UniMapper uses for saved versions and cache
    entries. Legacy controllers identify sites by name; the integration API
    uses a UUID. ``kind`` tells the client which API family the site came from.
    """

    id: str
    name: str
    kind: str = ""


class ControllerClient(ABC):
    mode = "base"

    @abstractmethod
    async def snapshot(self, site: str | None = None) -> Snapshot: ...

    @abstractmethod
    async def status(self) -> ControllerStatus: ...

    async def sites(self) -> list[SiteInfo]:
        return []

    async def login(self, username: str, password: str) -> LoginResult:
        return LoginResult("failed", "This controller mode does not use a login.")

    async def submit_totp(self, code: str) -> LoginResult:
        return LoginResult("failed", "This controller mode does not use TOTP.")

    async def close(self) -> None:
        return None

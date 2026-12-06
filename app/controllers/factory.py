"""Controller selection."""

from __future__ import annotations

from app.config import Settings
from app.controllers.base import ControllerClient
from app.controllers.demo import DemoClient
from app.controllers.integration import IntegrationClient
from app.controllers.legacy import LegacyClient
from app.store import Store


def build_controller(settings: Settings, store: Store) -> ControllerClient:
    mode = (settings.auth_mode or "demo").strip().lower()
    if mode == "local":
        return LegacyClient(settings, store)
    if mode == "apikey":
        return IntegrationClient(settings, store)
    return DemoClient()

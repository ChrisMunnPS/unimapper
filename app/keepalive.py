"""Optional keepalive pings for clients the controller reports offline.

Proxmox LXC containers that are running but idle can drop out of the UniFi
client list even though the host is up. This worker is opt-in
(``CLIENT_PING_ENABLED=true``) and sends one echo request to each wired IPv4
client the controller currently marks offline, at most ``CLIENT_PING_LIMIT``
per cycle and respecting ``CLIENT_PING_TIMEOUT``. It only observes the
controller and pings the client; nothing is written back to the controller.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import platform
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Iterable, Optional

from app.config import Settings
from app.controllers.registry import ControllerRegistry
from app.models import Client, Snapshot

logger = logging.getLogger("unimapper.keepalive")

PingFunc = Callable[[str, float], Awaitable[bool]]


def pingable_address(value: str) -> Optional[str]:
    """Return a pingable IPv4 address, or ``None`` for anything unsafe."""
    try:
        address = ipaddress.IPv4Address((value or "").strip())
    except ValueError:
        return None
    if (
        address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address.is_reserved
    ):
        return None
    return str(address)


def select_targets(clients: Iterable[Client]) -> list[Client]:
    """Wired, offline clients with a usable IPv4 address, deduplicated by IP."""
    targets: list[Client] = []
    seen: set[str] = set()
    for client in clients:
        if client.online or not client.wired:
            continue
        address = pingable_address(client.ip)
        if not address or address in seen:
            continue
        seen.add(address)
        targets.append(client)
    return targets


def ping_command(address: str, timeout: float) -> list[str]:
    if platform.system().lower().startswith("win"):
        return ["ping", "-n", "1", "-w", str(max(1, int(timeout * 1000))), address]
    return ["ping", "-c", "1", "-W", str(max(1, int(round(timeout)))), address]


async def ping(address: str, timeout: float = 2.0) -> bool:
    """Send one echo request through the OS ping tool."""
    try:
        process = await asyncio.create_subprocess_exec(
            *ping_command(address, timeout),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except (OSError, ValueError) as exc:
        logger.warning("Could not run ping for %s: %s", address, exc)
        return False
    try:
        code = await asyncio.wait_for(process.wait(), timeout=timeout + 2.0)
    except asyncio.TimeoutError:
        process.kill()
        try:
            await process.wait()
        except Exception:
            pass
        return False
    return code == 0


@dataclass
class KeepaliveState:
    runs: int = 0
    targets: int = 0
    replies: int = 0
    last_run: float = 0.0
    last_error: str = ""

    def as_dict(self) -> dict:
        return {
            "enabled": True,
            "runs": self.runs,
            "targets": self.targets,
            "replies": self.replies,
            "last_run": self.last_run,
            "last_error": self.last_error,
        }


class KeepaliveWorker:
    """Pings offline wired clients on a timer; disabled unless configured."""

    def __init__(
        self,
        settings: Settings,
        registry: ControllerRegistry,
        *,
        ping_func: Optional[PingFunc] = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.ping_func: PingFunc = ping_func or ping
        self.state = KeepaliveState()
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="unimapper-keepalive")

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass

    async def run_once(self) -> int:
        """Collect offline wired clients across controllers and ping them."""
        targets: list[Client] = []
        errors: list[str] = []
        for config in list(self.registry.controllers.values()):
            try:
                client = self.registry.client(config.id)
                snapshot: Snapshot = await client.snapshot(config.site or None)
            except Exception as exc:
                errors.append(f"{config.name}: {exc}")
                logger.warning("Keepalive could not read %s: %s", config.name, exc)
                continue
            targets.extend(select_targets(snapshot.clients))

        limit = max(0, int(self.settings.client_ping_limit))
        targets = targets[:limit] if limit else targets
        timeout = max(0.2, float(self.settings.client_ping_timeout))
        semaphore = asyncio.Semaphore(16)

        async def probe(client: Client) -> bool:
            address = pingable_address(client.ip)
            if not address:
                return False
            async with semaphore:
                try:
                    return bool(await self.ping_func(address, timeout))
                except Exception as exc:
                    logger.debug("Keepalive ping %s failed: %s", address, exc)
                    return False

        replies = sum(await asyncio.gather(*(probe(client) for client in targets)))
        self.state.runs += 1
        self.state.targets = len(targets)
        self.state.replies = int(replies)
        self.state.last_run = time.time()
        self.state.last_error = "; ".join(errors)
        if targets:
            logger.info(
                "Keepalive pinged %d offline wired client(s), %d replied",
                len(targets),
                replies,
            )
        return int(replies)

    async def _loop(self) -> None:
        interval = max(10, int(self.settings.client_ping_interval))
        # Give the app a moment to settle before the first cycle.
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=min(15.0, float(interval)))
            return
        except asyncio.TimeoutError:
            pass
        while not self._stop.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Keepalive cycle failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=float(interval))
            except asyncio.TimeoutError:
                continue

    def status(self) -> dict:
        return self.state.as_dict()

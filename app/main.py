"""FastAPI entrypoint: UI, diagram endpoints and auth flow."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import (
    __version__,
    auth,
    drawio,
    facts,
    handover,
    icons,
    keepalive,
    layout,
    pages,
    preflight,
    preview,
    redact as redact_mod,
    report,
    shares,
    topology,
    totp,
    versions,
)
from app import health as health_mod
from app import graph as graph_mod
from app.config import Settings, get_settings
from app.controllers.base import AuthRequired, ControllerError, ControllerStatus
from app.controllers.factory import build_controller
from app.controllers.legacy import LegacyClient
from app.controllers.registry import (
    GUEST_CONTROLLER_ID,
    ControllerConfigError,
    ControllerRegistry,
    load_controllers,
)
from app.models import Graph, Snapshot
from app.store import Store

logger = logging.getLogger("unimapper")

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class SnapshotCache:
    """Snapshots keyed by (controller id, site id)."""

    def __init__(self, ttl: float) -> None:
        self.ttl = max(1.0, float(ttl))
        self._items: dict[tuple[str, str], tuple[Snapshot, float]] = {}
        self.lock = asyncio.Lock()

    def get(self, key: tuple[str, str]) -> Snapshot | None:
        item = self._items.get(key)
        if item is None:
            return None
        snapshot, at = item
        if (time.monotonic() - at) >= self.ttl:
            self._items.pop(key, None)
            return None
        return snapshot

    def store(self, key: tuple[str, str], snapshot: Snapshot) -> None:
        self._items[key] = (snapshot, time.monotonic())

    def clear_controller(self, controller_id: str) -> None:
        for key in [key for key in self._items if key[0] == controller_id]:
            self._items.pop(key, None)

    def clear(self) -> None:
        self._items.clear()


class AuthThrottle:
    """Per-client failure window for the local login endpoints.

    This is deliberately in-process: UniMapper is a small local-first service.
    If you run several workers, put a shared limiter in front of it instead.
    """

    def __init__(self, limit: int = 8, window: float = 300.0) -> None:
        self.limit = max(1, int(limit))
        self.window = max(1.0, float(window))
        self._failures: dict[str, tuple[int, float]] = {}

    def retry_after(self, key: str) -> int:
        now = time.monotonic()
        count, reset = self._failures.get(key, (0, 0.0))
        if count < self.limit or now >= reset:
            return 0
        return max(1, int(reset - now) + 1)

    def fail(self, key: str) -> None:
        now = time.monotonic()
        count, reset = self._failures.get(key, (0, now + self.window))
        if now >= reset:
            count, reset = 0, now + self.window
        self._failures[key] = (count + 1, reset)
        if len(self._failures) > 2048:
            self._prune(now)

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)

    def _prune(self, now: float) -> None:
        for key, (_count, reset) in list(self._failures.items()):
            if now >= reset:
                self._failures.pop(key, None)


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _frame_sources(settings: Settings) -> str:
    sources = ["'self'"]
    parsed = urlparse(settings.drawio_url or "")
    if parsed.scheme and parsed.netloc:
        sources.append(f"{parsed.scheme}://{parsed.netloc}")
    host = (parsed.hostname or "").lower()
    if host.endswith("diagrams.net") and "https://*.diagrams.net" not in sources:
        sources.append("https://*.diagrams.net")
    return " ".join(dict.fromkeys(sources))


def _app_auth_on(settings: Settings) -> bool:
    return (settings.app_auth or "").strip().lower() == "local"


def _session_from_request(request: Request) -> Optional[auth.Session]:
    settings: Settings = request.app.state.settings
    if not _app_auth_on(settings):
        return None
    token = request.cookies.get(auth.COOKIE_NAME, "")
    return auth.resolve_session(
        request.app.state.store,
        token,
        max(60.0, settings.session_hours * 3600.0),
        max(3600.0, settings.session_max_days * 86400.0),
    )


def current_user(request: Request) -> Optional[auth.User]:
    if not _app_auth_on(request.app.state.settings):
        return auth.LOCAL_USER
    session = _session_from_request(request)
    return session.user if session else None


def require_user(request: Request) -> auth.User:
    user = current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="authentication_required")
    return user


def require_csrf(request: Request, user: auth.User = Depends(require_user)) -> auth.User:
    if not _app_auth_on(request.app.state.settings):
        return user
    session = _session_from_request(request)
    supplied = request.headers.get("x-csrf-token", "")
    if not session or not supplied or not hmac.compare_digest(supplied, session.csrf):
        raise HTTPException(status_code=403, detail="csrf_failed")
    return user


def _user_json(user: auth.User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "is_admin": user.is_admin,
        "can_edit": user.can_edit,
        "is_guest": user.is_guest,
    }


def _is_guest(request: Request) -> bool:
    user = current_user(request)
    return bool(user and user.is_guest)


def _version_visible(user: auth.User, row: dict) -> bool:
    """Guests can never open or diff saved versions outside the demo scope."""
    if not user.is_guest:
        return True
    return (row.get("controller") or "") == GUEST_CONTROLLER_ID


def _session_json(session: auth.Session) -> dict:
    return {
        "app_auth": "local",
        "authenticated": True,
        "setup_required": False,
        "user": _user_json(session.user),
        "csrf": session.csrf,
        "expires_at": session.expires_at,
    }


def _secure_cookie(request: Request, settings: Settings) -> bool:
    mode = (settings.cookie_secure or "auto").strip().lower()
    if mode in ("1", "true", "yes", "on"):
        return True
    if mode in ("0", "false", "no", "off"):
        return False
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or forwarded == "https"


def _set_session_cookie(response: Response, request: Request, session: auth.Session) -> None:
    settings: Settings = request.app.state.settings
    response.set_cookie(
        auth.COOKIE_NAME,
        session.token,
        max_age=max(60, settings.session_hours * 3600),
        httponly=True,
        samesite="lax",
        secure=_secure_cookie(request, settings),
        path="/",
    )


def _clear_session_cookie(response: Response, request: Request) -> None:
    settings: Settings = request.app.state.settings
    response.delete_cookie(
        auth.COOKIE_NAME,
        path="/",
        secure=_secure_cookie(request, settings),
        httponly=True,
        samesite="lax",
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    store = Store(settings.data_dir, settings.secret_key)
    store.prune_sessions(time.time())
    # Keep recently expired links visible in the UI; drop old rows at startup.
    store.prune_shares(time.time() - 30 * 86400)
    controllers, default_controller = load_controllers(settings)
    registry = ControllerRegistry(settings, store, controllers, default_controller)
    store.backfill_version_controller(default_controller)
    app.state.settings = settings
    app.state.store = store
    app.state.registry = registry
    app.state.cache = SnapshotCache(settings.snapshot_ttl)
    for config in controllers:
        logger.info(
            "Controller %s (%s) mode=%s",
            config.id,
            config.name,
            config.auth_mode,
        )
    app.state.auth_throttle = AuthThrottle()
    app.state.app_login_throttle = AuthThrottle()
    app.state.icon_pack = icons.IconPack(
        settings.resolved_icons_dir(),
        max_bytes=settings.icon_max_kb * 1024,
    )
    icon_count = app.state.icon_pack.count()
    if icon_count:
        logger.info(
            "Loaded %d device icon(s) from %s",
            icon_count,
            settings.resolved_icons_dir(),
        )
    else:
        logger.info(
            "No device icons in %s; using native shapes",
            settings.resolved_icons_dir(),
        )
    if not _app_auth_on(settings) and settings.host not in ("127.0.0.1", "localhost", "::1"):
        logger.warning(
            "APP_AUTH=off while HOST=%s: anyone who can reach this port can read "
            "topology and save or delete diagrams.",
            settings.host,
        )
    if _app_auth_on(settings) and store.count_users() == 0:
        logger.warning(
            "APP_AUTH=local with no accounts: complete first-run setup at / "
            "before exposing this service."
        )
    app.state.keepalive = None
    if settings.client_ping_enabled:
        worker = keepalive.KeepaliveWorker(settings, registry)
        worker.start()
        app.state.keepalive = worker
        logger.info(
            "Client keepalive pings enabled: every %ss, timeout %ss, up to %s clients/cycle",
            settings.client_ping_interval,
            settings.client_ping_timeout,
            settings.client_ping_limit,
        )
    try:
        yield
    finally:
        if getattr(app.state, "keepalive", None):
            await app.state.keepalive.stop()
        await registry.close()
        store.close()


app = FastAPI(
    title="UniMapper",
    description="UniFi topology diagrams for draw.io.",
    version=__version__,
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    nonce = secrets.token_urlsafe(18)
    request.state.csp_nonce = nonce
    settings = get_settings()
    too_large = False
    if request.method in ("POST", "PUT", "PATCH") and request.url.path.startswith("/api/versions"):
        raw_length = request.headers.get("content-length", "")
        try:
            too_large = bool(raw_length) and int(raw_length) > settings.max_version_mb * 1024 * 1024 + 65_536
        except ValueError:
            too_large = False
    if too_large:
        response = JSONResponse(
            {"detail": f"Diagram uploads are limited to {settings.max_version_mb} MB."},
            status_code=413,
        )
    else:
        response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        f"style-src 'self' 'nonce-{nonce}'; "
        "img-src 'self' data: blob:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        f"frame-src {_frame_sources(settings)}; "
        "frame-ancestors 'self'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/"):
        # Assets are versioned with ?v=<app version>, but revalidate anyway so
        # an upgrade never leaves a browser running the previous UI.
        response.headers["Cache-Control"] = "no-cache"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024)


class TotpBody(BaseModel):
    code: str = Field(min_length=1, max_length=16)


class SetupBody(BaseModel):
    username: str = Field(
        min_length=3,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$",
    )
    password: str = Field(min_length=1, max_length=1024)


class NewUserBody(SetupBody):
    role: Literal["admin", "editor", "viewer"] = "viewer"


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class VersionBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    note: str = Field("", max_length=500)
    xml: str = Field(min_length=1)
    controller: str = Field("", max_length=64)
    site: str = Field("", max_length=128)
    clients: Literal["all", "wired", "none"] = "wired"
    hide_offline: bool = True
    unmanaged: bool = True
    max_clients: int = Field(60, ge=0, le=500)
    vlan: Optional[int] = Field(None, ge=1, le=4094)
    labels: Literal["ports", "speeds", "none"] = "ports"
    focus: str = Field("", max_length=256)
    ports_on_devices: bool = True
    exclude_devices: list[str] = Field(default_factory=list)
    hide_ports: list[str] = Field(default_factory=list)
    collapse_ports: list[str] = Field(default_factory=list)


class ShareBody(BaseModel):
    controller: str = Field("", max_length=64)
    site: str = Field("", max_length=128)
    label: str = Field("", max_length=120)
    expiry_days: int = Field(7, ge=1, le=shares.MAX_EXPIRY_DAYS)
    redact: bool = True
    include_report: bool = True
    clients: Literal["all", "wired", "none"] = "wired"
    hide_offline: bool = True
    unmanaged: bool = True
    max_clients: int = Field(60, ge=0, le=500)
    vlan: Optional[int] = Field(None, ge=1, le=4094)
    labels: Literal["ports", "speeds", "none"] = "ports"
    focus: str = Field("", max_length=256)
    ports_on_devices: bool = True
    exclude_devices: list[str] = Field(default_factory=list)
    hide_ports: list[str] = Field(default_factory=list)
    collapse_ports: list[str] = Field(default_factory=list)


class DiagramParams:
    def __init__(
        self,
        clients: str = Query("wired", pattern="^(all|wired|none)$"),
        hide_offline: bool = Query(True),
        unmanaged: bool = Query(True),
        max_clients: int = Query(60, ge=0, le=500),
        vlan: Optional[int] = Query(None),
        labels: str = Query("ports", pattern="^(ports|speeds|none)$"),
        focus: str = Query("", max_length=256),
        ports_on_devices: bool = Query(True),
        exclude_devices: str = Query("", max_length=4000),
        hide_ports: str = Query("", max_length=4000),
        collapse_ports: str = Query("", max_length=4000),
        legend: bool = Query(True),
        theme: str = Query("light", pattern="^(light|dark)$"),
        controller: str = Query("", max_length=64),
        site: str = Query("", max_length=128),
    ) -> None:
        self.filters = graph_mod.Filters(
            clients=clients,
            hide_offline=hide_offline,
            unmanaged=unmanaged,
            max_clients=max_clients,
            vlan=vlan,
            labels=labels,
            focus=focus,
            ports_on_devices=ports_on_devices,
            exclude_devices=exclude_devices.split(",") if exclude_devices else [],
            hide_ports=hide_ports.split(",") if hide_ports else [],
            collapse_ports=collapse_ports.split(",") if collapse_ports else [],
            legend=legend,
        )
        self.theme = theme
        self.controller = controller
        self.site = site
        self.force = False


class ScopeParams:
    """Controller + site selection shared by every snapshot-backed endpoint."""

    def __init__(
        self,
        controller: str = Query("", max_length=64),
        site: str = Query("", max_length=128),
    ) -> None:
        self.controller = controller
        self.site = site


def _scope(request: Request, controller: str | None, site: str | None) -> tuple[str, str]:
    registry: ControllerRegistry = request.app.state.registry
    config = registry.config_for(controller, guest=_is_guest(request))
    return config.id, (site or config.site or "").strip()


async def _get_snapshot(
    request: Request,
    controller: str | None = None,
    site: str | None = None,
    force: bool = False,
) -> Snapshot:
    registry: ControllerRegistry = request.app.state.registry
    try:
        controller_id, site_id = _scope(request, controller, site)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    key = (controller_id, site_id)
    cache: SnapshotCache = request.app.state.cache
    cached = cache.get(key)
    if cached is not None and not force:
        return cached
    async with cache.lock:
        cached = cache.get(key)
        if cached is not None and not force:
            return cached
        try:
            client = registry.client_for(controller_id, guest=_is_guest(request))
            snapshot = await client.snapshot(site_id or None)
        except AuthRequired as exc:
            raise HTTPException(status_code=401, detail="auth_required") from exc
        except ControllerConfigError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ControllerError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if force:
            cache.clear_controller(controller_id)
        cache.store(key, snapshot)
        cache.store((controller_id, snapshot.site), snapshot)
        return snapshot


def _maybe_redact(snapshot: Snapshot, enabled: bool) -> Snapshot:
    """Mask addresses, MACs and client names for a deliberately shared export."""
    return redact_mod.redact_snapshot(snapshot, controller="hidden") if enabled else snapshot


def _extra_pages(snapshot: Snapshot, filters: graph_mod.Filters) -> list[tuple[str, Graph]]:
    """Build derived pages, never letting a page bug break the topology."""
    try:
        return pages.build_pages(snapshot, filters)
    except Exception:
        logger.exception("Could not build extra diagram pages")
        return []


def _render(
    request: Request,
    snapshot: Snapshot,
    params: DiagramParams,
    include_pages: bool = True,
):
    graph = graph_mod.build_graph(snapshot, params.filters)
    icons.decorate(graph, getattr(request.app.state, "icon_pack", None))
    layout.layout_graph(graph)
    if not include_pages:
        return graph, drawio.emit_drawio(graph, "Topology")
    xml = drawio.emit_drawio_pages(
        [("Topology", graph), *_extra_pages(snapshot, params.filters)]
    )
    return graph, xml


def _branding(settings: Settings) -> dict[str, str]:
    return {
        "company": (settings.report_company or "").strip(),
        "prepared_by": (settings.report_prepared_by or "").strip(),
        "logo": report.logo_src(settings.report_logo or ""),
    }


def _report_data(snapshot: Snapshot, settings: Settings) -> dict:
    return report.build_report(snapshot, branding=_branding(settings))


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    settings: Settings = request.app.state.settings
    config = {
        "drawioUrl": settings.drawio_url,
        "embed": settings.drawio_embed,
        "authMode": settings.auth_mode,
        "controller": settings.resolved_controller_url(),
        "version": __version__,
        "appAuth": "local" if _app_auth_on(settings) else "off",
        "guestUsername": auth.GUEST_USERNAME,
        "guestPassword": auth.GUEST_PASSWORD,
        "passwordMinLength": auth.MIN_PASSWORD_LENGTH,
        "versionRetention": settings.version_retention,
        "maxVersionMB": settings.max_version_mb,
        "reportCompany": settings.report_company,
        "reportPreparedBy": settings.report_prepared_by,
        "shareMaxDays": shares.MAX_EXPIRY_DAYS,
    }
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"config": config, "nonce": getattr(request.state, "csp_nonce", "")},
    )


def _login_throttle_keys(request: Request, username: str) -> tuple[AuthThrottle, tuple[str, str]]:
    throttle: AuthThrottle = request.app.state.app_login_throttle
    ip = _client_key(request)
    keys = (ip, f"{ip}|{(username or '').strip().lower()}")
    for key in keys:
        retry = throttle.retry_after(key)
        if retry:
            raise HTTPException(
                status_code=429,
                detail=f"Too many sign-in attempts. Try again in {retry} seconds.",
                headers={"Retry-After": str(retry)},
            )
    return throttle, keys


@app.get("/api/session")
async def session_info(request: Request):
    settings: Settings = request.app.state.settings
    if not _app_auth_on(settings):
        return {
            "app_auth": "off",
            "authenticated": True,
            "setup_required": False,
            "user": _user_json(auth.LOCAL_USER),
            "csrf": "",
        }
    session = _session_from_request(request)
    if session:
        return _session_json(session)
    return {
        "app_auth": "local",
        "authenticated": False,
        "setup_required": request.app.state.store.count_users() == 0,
        "user": None,
        "csrf": "",
    }


@app.post("/api/setup")
async def setup(request: Request, body: SetupBody):
    settings: Settings = request.app.state.settings
    if not _app_auth_on(settings):
        raise HTTPException(status_code=400, detail="Local sign-in is disabled (APP_AUTH=off).")
    if _is_guest(request):
        raise HTTPException(status_code=403, detail="The guest demo is read-only.")
    try:
        auth.validate_password(body.password)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    store: Store = request.app.state.store
    try:
        password_hash = await asyncio.to_thread(auth.hash_password, body.password)
        record = store.create_first_admin(body.username.strip(), password_hash)
    except ValueError as exc:
        code = str(exc)
        if code == "setup_complete":
            raise HTTPException(status_code=409, detail="Setup is already complete. Sign in instead.") from exc
        if code == "username_reserved":
            raise HTTPException(
                status_code=409,
                detail="That username is reserved for the built-in guest demo.",
            ) from exc
        raise HTTPException(status_code=409, detail="That username is already taken.") from exc
    user = auth.User(id=int(record["id"]), username=record["username"], role=record["role"])
    session = auth.start_session(
        store,
        user,
        settings.session_hours * 3600.0,
        settings.session_max_days * 86400.0,
        request.headers.get("user-agent", ""),
    )
    response = JSONResponse(_session_json(session), status_code=201)
    _set_session_cookie(response, request, session)
    logger.info("Created first administrator account %r", user.username)
    return response


@app.post("/api/login")
async def app_login(request: Request, body: LoginBody):
    settings: Settings = request.app.state.settings
    if not _app_auth_on(settings):
        raise HTTPException(status_code=400, detail="Local sign-in is disabled (APP_AUTH=off).")
    throttle, keys = _login_throttle_keys(request, body.username)
    store: Store = request.app.state.store
    user = await asyncio.to_thread(auth.authenticate, store, body.username, body.password)
    if not user:
        for key in keys:
            throttle.fail(key)
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    for key in keys:
        throttle.reset(key)
    session = auth.start_session(
        store,
        user,
        settings.session_hours * 3600.0,
        settings.session_max_days * 86400.0,
        request.headers.get("user-agent", ""),
    )
    response = JSONResponse(_session_json(session))
    _set_session_cookie(response, request, session)
    return response


@app.post("/api/logout")
async def app_logout(request: Request, user: auth.User = Depends(require_user)):
    session = _session_from_request(request)
    if session:
        auth.end_session(request.app.state.store, session.token)
    response = JSONResponse({"ok": True})
    _clear_session_cookie(response, request)
    return response


@app.get("/api/status")
async def status(
    request: Request,
    controller: str = Query("", max_length=64),
    site: str = Query("", max_length=128),
    user: auth.User = Depends(require_user),
):
    settings: Settings = request.app.state.settings
    registry: ControllerRegistry = request.app.state.registry
    guest = user.is_guest
    client = None
    try:
        config = registry.config_for(controller, guest=guest)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        client = registry.client_for(config.id, guest=guest)
        state: ControllerStatus = await client.status()
    except Exception as exc:  # status must never take the UI down
        state = ControllerStatus(
            mode=config.auth_mode, authenticated=False, detail=str(exc)
        )
    return {
        "app": settings.app_name,
        "version": __version__,
        "mode": state.mode,
        "authenticated": state.authenticated,
        "auth_required": not state.authenticated and state.mode == "local",
        "can_login": (not guest) and isinstance(client, LegacyClient),
        "site": site or config.site or state.site,
        "controller": state.controller,
        "controller_id": config.id,
        "controller_name": config.name,
        "detail": state.detail,
        "drawio_url": settings.drawio_url,
        "embed": settings.drawio_embed,
        "icons": (
            request.app.state.icon_pack.count()
            if getattr(request.app.state, "icon_pack", None)
            else 0
        ),
        "app_auth": settings.app_auth,
        "user": _user_json(user),
        "can_manage_users": user.is_admin,
        "keepalive": (
            {"enabled": False}
            if guest
            else (
                request.app.state.keepalive.status()
                if getattr(request.app.state, "keepalive", None)
                else {"enabled": False}
            )
        ),
    }


@app.get("/api/controllers")
async def controllers(request: Request, _user: auth.User = Depends(require_user)):
    registry: ControllerRegistry = request.app.state.registry
    return registry.public(guest=_user.is_guest)


@app.get("/api/sites")
async def controller_sites(
    request: Request,
    controller: str = Query("", max_length=64),
    _user: auth.User = Depends(require_user),
):
    registry: ControllerRegistry = request.app.state.registry
    guest = _user.is_guest
    try:
        config = registry.config_for(controller, guest=guest)
        client = registry.client_for(config.id, guest=guest)
        infos = await client.sites()
    except AuthRequired as exc:
        raise HTTPException(status_code=401, detail="auth_required") from exc
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ControllerError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    allowed = {item.lower() for item in config.sites}
    if allowed:
        infos = [
            info
            for info in infos
            if info.id.lower() in allowed or info.name.lower() in allowed
        ]
    wanted = (config.site or "").strip().lower()
    default_id = ""
    if wanted:
        for info in infos:
            if wanted in (info.id.lower(), info.name.lower()):
                default_id = info.id
                break
    if not default_id:
        default_id = infos[0].id if infos else (config.site or "")
    return {
        "controller": config.id,
        "default": default_id,
        "sites": [{"id": info.id, "name": info.name} for info in infos],
    }


@app.get("/api/preflight")
async def controller_preflight(
    request: Request,
    controller: str = Query("", max_length=64),
    site: str = Query("", max_length=128),
    _user: auth.User = Depends(require_user),
):
    """Connection checklist used by the *Test connection* button."""
    registry: ControllerRegistry = request.app.state.registry
    guest = _user.is_guest
    try:
        config = registry.config_for(controller, guest=guest)
        client = registry.client_for(config.id, guest=guest)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    state: Optional[ControllerStatus] = None
    try:
        state = await client.status()
    except Exception:  # status is diagnostic; never take the panel down
        state = None

    sites = []
    sites_error = ""
    try:
        sites = await client.sites()
    except AuthRequired:
        sites_error = "Sign in to the controller to list its sites."
    except ControllerError as exc:
        sites_error = str(exc)
    except Exception as exc:
        sites_error = str(exc)

    snapshot: Optional[Snapshot] = None
    snapshot_error = ""
    try:
        snapshot = await _get_snapshot(request, config.id, site)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else "Controller request failed."
        snapshot_error = detail
    except Exception as exc:
        snapshot_error = str(exc)

    return preflight.assess(
        controller=config,
        status=state,
        sites=sites,
        sites_error=sites_error,
        snapshot=snapshot,
        snapshot_error=snapshot_error,
        allow_insecure_tls=config.allow_insecure_tls,
        icon_count=(
            request.app.state.icon_pack.count()
            if getattr(request.app.state, "icon_pack", None)
            else 0
        ),
        login_available=isinstance(client, LegacyClient),
    )


@app.get("/api/topology")
async def filter_topology(
    request: Request,
    vlan: Optional[int] = Query(None, ge=1, le=4094),
    hide_offline: bool = Query(True),
    scope: ScopeParams = Depends(),
    _user: auth.User = Depends(require_user),
):
    """Device/port inventory for the interactive filter picker."""
    snapshot = await _get_snapshot(request, scope.controller, scope.site)
    return topology.filter_options(snapshot, vlan=vlan, hide_offline=hide_offline)


def _auth_throttle(request: Request) -> tuple[AuthThrottle, str]:
    throttle: AuthThrottle = request.app.state.auth_throttle
    key = _client_key(request)
    retry = throttle.retry_after(key)
    if retry:
        raise HTTPException(
            status_code=429,
            detail=f"Too many sign-in attempts. Try again in {retry} seconds.",
            headers={"Retry-After": str(retry)},
        )
    return throttle, key


@app.post("/api/auth/login")
async def login(
    request: Request,
    body: LoginBody,
    controller: str = Query("", max_length=64),
    _user: auth.User = Depends(require_csrf),
):
    if _user.is_guest:
        raise HTTPException(
            status_code=403,
            detail="The guest demo is read-only and cannot sign in to a controller.",
        )
    registry: ControllerRegistry = request.app.state.registry
    try:
        config = registry.config(controller)
        client = registry.client(config.id)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not isinstance(client, LegacyClient):
        raise HTTPException(status_code=400, detail="Login is only used when AUTH_MODE=local.")
    throttle, key = _auth_throttle(request)
    result = await client.login(body.username, body.password)
    if result.status == "ok":
        throttle.reset(key)
        request.app.state.cache.clear_controller(config.id)
    elif result.status == "failed":
        throttle.fail(key)
    return {"status": result.status, "message": result.message}


@app.post("/api/auth/totp")
async def submit_totp(
    request: Request,
    body: TotpBody,
    controller: str = Query("", max_length=64),
    _user: auth.User = Depends(require_csrf),
):
    if _user.is_guest:
        raise HTTPException(
            status_code=403,
            detail="The guest demo is read-only and cannot sign in to a controller.",
        )
    registry: ControllerRegistry = request.app.state.registry
    try:
        config = registry.config(controller)
        client = registry.client(config.id)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not isinstance(client, LegacyClient):
        raise HTTPException(status_code=400, detail="Login is only used when AUTH_MODE=local.")
    throttle, key = _auth_throttle(request)
    code = totp.normalise(body.code)
    if not 6 <= len(code) <= 8:
        raise HTTPException(
            status_code=400,
            detail="Enter the 6-digit code from your authenticator app.",
        )
    result = await client.submit_totp(code)
    if result.status == "ok":
        throttle.reset(key)
        request.app.state.cache.clear_controller(config.id)
    elif result.status == "failed":
        throttle.fail(key)
    return {"status": result.status, "message": result.message}


@app.get("/api/diagram")
async def diagram(
    request: Request,
    params: DiagramParams = Depends(),
    refresh: bool = Query(False),
    redact: bool = Query(False),
    _user: auth.User = Depends(require_user),
):
    snapshot = await _get_snapshot(request, params.controller, params.site, force=refresh)
    snapshot = _maybe_redact(snapshot, redact)
    graph, xml = _render(request, snapshot, params)
    return {
        "xml": xml,
        "stats": graph.stats,
        "wan": health_mod.wan_summary(snapshot),
        "warnings": graph.warnings,
        "width": round(graph.width),
        "height": round(graph.height),
        "site": snapshot.site_name,
        "site_id": snapshot.site,
        "generated_at": snapshot.generated_at.isoformat(),
        "revision": versions.snapshot_revision(snapshot),
    }


@app.get("/api/diagram.drawio")
async def download(
    request: Request,
    params: DiagramParams = Depends(),
    refresh: bool = Query(False),
    redact: bool = Query(False),
    _user: auth.User = Depends(require_user),
):
    snapshot = await _get_snapshot(request, params.controller, params.site, force=refresh)
    snapshot = _maybe_redact(snapshot, redact)
    _graph, xml = _render(request, snapshot, params)
    filename = _filename(snapshot.site_name or snapshot.site)
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/preview.svg")
async def preview_svg(
    request: Request,
    params: DiagramParams = Depends(),
    refresh: bool = Query(False),
    redact: bool = Query(False),
    _user: auth.User = Depends(require_user),
):
    snapshot = await _get_snapshot(request, params.controller, params.site, force=refresh)
    snapshot = _maybe_redact(snapshot, redact)
    graph, _xml = _render(request, snapshot, params, include_pages=False)
    return Response(
        content=preview.emit_svg(graph, theme=params.theme),
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/report")
async def site_report(
    request: Request,
    refresh: bool = Query(False),
    redact: bool = Query(False),
    scope: ScopeParams = Depends(),
    _user: auth.User = Depends(require_user),
):
    snapshot = await _get_snapshot(request, scope.controller, scope.site, force=refresh)
    return _report_data(_maybe_redact(snapshot, redact), request.app.state.settings)


@app.get("/api/report.md")
async def site_report_markdown(
    request: Request,
    refresh: bool = Query(False),
    redact: bool = Query(False),
    scope: ScopeParams = Depends(),
    _user: auth.User = Depends(require_user),
):
    snapshot = await _get_snapshot(request, scope.controller, scope.site, force=refresh)
    snapshot = _maybe_redact(snapshot, redact)
    return Response(
        content=report.to_markdown(_report_data(snapshot, request.app.state.settings)),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{report.filename(snapshot, "md")}"'
        },
    )


@app.get("/api/report.html")
async def site_report_html(
    request: Request,
    refresh: bool = Query(False),
    redact: bool = Query(False),
    scope: ScopeParams = Depends(),
    _user: auth.User = Depends(require_user),
):
    snapshot = await _get_snapshot(request, scope.controller, scope.site, force=refresh)
    snapshot = _maybe_redact(snapshot, redact)
    return Response(
        content=report.to_html(
            _report_data(snapshot, request.app.state.settings),
            nonce=getattr(request.state, "csp_nonce", ""),
        ),
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{report.filename(snapshot, "html")}"'
        },
    )


@app.get("/api/handover.zip")
async def handover_pack(
    request: Request,
    params: DiagramParams = Depends(),
    redact: bool = Query(False),
    _user: auth.User = Depends(require_user),
):
    """Zip with the diagram, preview, branded report, CSVs and metadata."""
    settings: Settings = request.app.state.settings
    snapshot = await _get_snapshot(request, params.controller, params.site)
    snapshot = _maybe_redact(snapshot, redact)
    graph, xml = _render(request, snapshot, params)
    payload = handover.build_pack(
        snapshot,
        graph,
        xml,
        _report_data(snapshot, settings),
        app_version=__version__,
    )
    filename = handover.filename(snapshot)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# -- read-only shares --------------------------------------------------


def _filters_from_share(body: ShareBody) -> graph_mod.Filters:
    return graph_mod.Filters(
        clients=body.clients,
        hide_offline=body.hide_offline,
        unmanaged=body.unmanaged,
        max_clients=body.max_clients,
        vlan=body.vlan,
        labels=body.labels,
        focus=body.focus,
        ports_on_devices=body.ports_on_devices,
        exclude_devices=body.exclude_devices,
        hide_ports=body.hide_ports,
        collapse_ports=body.collapse_ports,
    )


def _share_json(
    row: dict,
    *,
    store: Store,
    base_url: str = "",
) -> dict:
    state = shares.public_state(row)
    token = shares.token_for(store, row["id"], float(row["expires_at"])) if state == "active" else ""
    path = f"/share/{token}" if token else ""
    return {
        "id": row["id"],
        "label": row.get("label") or "",
        "controller": row.get("controller") or "",
        "site": row.get("site") or "",
        "site_name": row.get("site_name") or "",
        "redact": bool(row.get("redact")),
        "include_report": bool(row.get("include_report")),
        "created_at": versions.iso_from_epoch(row.get("created_at")),
        "created_label": time.strftime("%d %b %Y", time.localtime(row["created_at"]))
        if row.get("created_at")
        else "",
        "expires_at": versions.iso_from_epoch(row.get("expires_at")),
        "expires_label": time.strftime("%d %b %Y", time.localtime(row["expires_at"]))
        if row.get("expires_at")
        else "",
        "created_by_name": row.get("created_by_name") or "",
        "views": int(row.get("views") or 0),
        "last_viewed_at": versions.iso_from_epoch(row.get("last_viewed_at"))
        if row.get("last_viewed_at")
        else None,
        "state": state,
        "path": path,
        "url": (base_url.rstrip("/") + path) if base_url and path else path,
    }


def _shared_record(request: Request, token: str) -> dict:
    store: Store = request.app.state.store
    parsed = shares.parse_token(store, token)
    if not parsed:
        raise HTTPException(status_code=404, detail="This link is not valid.")
    share_id, expires_at = parsed
    row = store.get_share(share_id)
    if not row or int(row.get("expires_at") or 0) != int(expires_at):
        raise HTTPException(status_code=404, detail="This link is not valid.")
    state = shares.public_state(row)
    if state == "revoked":
        raise HTTPException(status_code=410, detail="This link was revoked by its owner.")
    if state == "expired":
        raise HTTPException(status_code=410, detail="This link has expired.")
    return row


@app.post("/api/shares", status_code=201)
async def create_share(
    request: Request,
    body: ShareBody,
    user: auth.User = Depends(require_csrf),
):
    _require_editor(user)
    settings: Settings = request.app.state.settings
    store: Store = request.app.state.store
    try:
        controller_id, _resolved_site = _scope(request, body.controller, body.site)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    snapshot = await _get_snapshot(request, controller_id, body.site)
    filters = _filters_from_share(body)
    source = _maybe_redact(snapshot, body.redact)
    graph = graph_mod.build_graph(source, filters)
    icons.decorate(graph, getattr(request.app.state, "icon_pack", None))
    layout.layout_graph(graph)
    xml = drawio.emit_drawio_pages(
        [("Topology", graph), *_extra_pages(source, filters)]
    )
    svg = preview.emit_svg(graph, theme="light")
    report_data = _report_data(source, settings)
    if not body.include_report:
        # Keep the cover and headline metrics, drop the detailed tables that
        # contain client and configuration data.
        report_data = {
            key: report_data[key]
            for key in ("meta", "cover", "branding", "score", "summary", "warnings")
            if key in report_data
        }
        report_data["sections"] = []
        report_data["charts"] = []
        report_data["recommendations"] = []
        report_data["toc"] = []
        report_data["executive_summary"] = []

    now = time.time()
    expires_at = shares.expiry_from_days(body.expiry_days)
    share_id = shares.new_id()
    record = {
        "id": share_id,
        "controller": controller_id,
        "site": snapshot.site,
        "site_name": snapshot.site_name,
        "label": (body.label or "").strip()[:120],
        "filters": json.dumps(versions.scope_key(filters)),
        "redact": int(bool(body.redact)),
        "include_report": int(bool(body.include_report)),
        "xml": xml,
        "svg": svg,
        "report_json": json.dumps(report_data),
        "revision": versions.snapshot_revision(snapshot),
        "generated_at": snapshot.generated_at.isoformat(),
        "created_at": now,
        "created_by": user.id or None,
        "created_by_name": user.username,
        "expires_at": expires_at,
        "revoked": 0,
        "views": 0,
        "last_viewed_at": 0.0,
    }
    saved = store.create_share(record)
    base_url = str(request.base_url)
    return {"share": _share_json(saved, store=store, base_url=base_url)}


@app.get("/api/shares")
async def list_shares(
    request: Request,
    scope: ScopeParams = Depends(),
    user: auth.User = Depends(require_user),
):
    store: Store = request.app.state.store
    try:
        controller_id, site_id = _scope(request, scope.controller, scope.site)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    rows = store.list_shares(controller=controller_id, site=site_id or None)
    base_url = str(request.base_url)
    return {
        "shares": [_share_json(row, store=store, base_url=base_url) for row in rows],
        "can_edit": user.can_edit,
    }


@app.delete("/api/shares/{share_id}")
async def revoke_share(
    request: Request,
    share_id: str,
    user: auth.User = Depends(require_csrf),
):
    _require_editor(user)
    if not request.app.state.store.revoke_share(share_id):
        raise HTTPException(status_code=404, detail="Share not found.")
    return {"ok": True}


@app.get("/share/{token}/diagram.svg")
async def shared_diagram(request: Request, token: str):
    row = _shared_record(request, token)
    return Response(
        content=row.get("svg") or "",
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/share/{token}.drawio")
async def shared_drawio(request: Request, token: str):
    row = _shared_record(request, token)
    filename = _filename(row.get("site_name") or row.get("site") or "topology")
    return Response(
        content=row.get("xml") or "",
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/share/{token}", response_class=HTMLResponse)
async def shared_page(request: Request, token: str):
    row = _shared_record(request, token)
    request.app.state.store.record_share_view(row["id"], time.time())
    data = json.loads(row.get("report_json") or "{}")
    return templates.TemplateResponse(
        request=request,
        name="share.html",
        context={
            "share": _share_json(row, store=request.app.state.store),
            "token": token,
            "data": data,
            "version": __version__,
            "nonce": getattr(request.state, "csp_nonce", ""),
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/share/{token}/report.md")
async def shared_report_markdown(request: Request, token: str):
    row = _shared_record(request, token)
    if not row.get("include_report"):
        raise HTTPException(status_code=404, detail="The report was not included in this link.")
    data = json.loads(row.get("report_json") or "{}")
    return Response(
        content=report.to_markdown(data),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="unimapper-report.md"'},
    )


@app.get("/share/{token}/report.html")
async def shared_report_html(request: Request, token: str):
    row = _shared_record(request, token)
    if not row.get("include_report"):
        raise HTTPException(status_code=404, detail="The report was not included in this link.")
    data = json.loads(row.get("report_json") or "{}")
    return Response(
        content=report.to_html(data, nonce=getattr(request.state, "csp_nonce", "")),
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


# -- local accounts ----------------------------------------------------


def _require_admin(user: auth.User) -> None:
    if user.is_guest:
        raise HTTPException(status_code=403, detail="The guest demo is read-only.")
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Administrator role required.")


def _require_editor(user: auth.User) -> None:
    if user.is_guest:
        raise HTTPException(status_code=403, detail="The guest demo is read-only.")
    if not user.can_edit:
        raise HTTPException(status_code=403, detail="Editor role required.")


def _require_local_auth(settings: Settings) -> None:
    if not _app_auth_on(settings):
        raise HTTPException(status_code=400, detail="APP_AUTH=off does not use local accounts.")


def _public_user(record: dict) -> dict:
    return {
        "id": int(record["id"]),
        "username": record["username"],
        "role": record["role"],
        "created_at": versions.iso_from_epoch(record.get("created_at")),
        "updated_at": versions.iso_from_epoch(record.get("updated_at")),
    }


@app.get("/api/users")
async def list_app_users(request: Request, user: auth.User = Depends(require_user)):
    settings: Settings = request.app.state.settings
    _require_local_auth(settings)
    _require_admin(user)
    return {"users": [_public_user(record) for record in request.app.state.store.list_users()]}


@app.post("/api/users", status_code=201)
async def create_app_user(
    request: Request,
    body: NewUserBody,
    user: auth.User = Depends(require_csrf),
):
    settings: Settings = request.app.state.settings
    _require_local_auth(settings)
    _require_admin(user)
    try:
        created = await asyncio.to_thread(
            auth.create_user,
            request.app.state.store,
            body.username,
            body.password,
            body.role,
        )
    except auth.ReservedUsernameError as exc:
        raise HTTPException(
            status_code=409,
            detail="That username is reserved for the built-in guest demo.",
        ) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        if str(exc) == "username_taken":
            raise HTTPException(status_code=409, detail="That username is already taken.") from exc
        raise HTTPException(status_code=400, detail="Could not create the account.") from exc
    return {"user": _user_json(created)}


@app.post("/api/users/{user_id}/password")
async def reset_app_password(
    request: Request,
    user_id: int,
    body: PasswordBody,
    user: auth.User = Depends(require_csrf),
):
    settings: Settings = request.app.state.settings
    _require_local_auth(settings)
    _require_admin(user)
    store: Store = request.app.state.store
    target = store.get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Account not found.")
    try:
        auth.validate_password(body.password)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    password_hash = await asyncio.to_thread(auth.hash_password, body.password)
    store.set_user_password(user_id, password_hash)
    if user_id != user.id:
        store.delete_sessions_for_user(user_id)
    return {"ok": True, "user": _public_user(store.get_user(user_id) or target)}


@app.delete("/api/users/{user_id}")
async def delete_app_user(
    request: Request,
    user_id: int,
    user: auth.User = Depends(require_csrf),
):
    settings: Settings = request.app.state.settings
    _require_local_auth(settings)
    _require_admin(user)
    try:
        deleted = request.app.state.store.delete_user(user_id, acting_user_id=user.id)
    except ValueError as exc:
        if str(exc) == "cannot_delete_self":
            raise HTTPException(status_code=400, detail="You cannot delete your own account.") from exc
        if str(exc) == "builtin_account":
            raise HTTPException(
                status_code=400,
                detail="The guest demo is built in and cannot be deleted.",
            ) from exc
        raise HTTPException(
            status_code=400,
            detail="The last administrator cannot be deleted. Create another admin first.",
        ) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Account not found.")
    return {"ok": True}


# -- diagram versions --------------------------------------------------


def _filters_from_version(body: VersionBody) -> graph_mod.Filters:
    return graph_mod.Filters(
        clients=body.clients,
        hide_offline=body.hide_offline,
        unmanaged=body.unmanaged,
        max_clients=body.max_clients,
        vlan=body.vlan,
        labels=body.labels,
        focus=body.focus,
        ports_on_devices=body.ports_on_devices,
        exclude_devices=body.exclude_devices,
        hide_ports=body.hide_ports,
        collapse_ports=body.collapse_ports,
    )


def _summary(row: dict) -> dict:
    data = dict(row)
    data.pop("xml", None)
    if "facts" in data:
        raw = data.pop("facts")
        try:
            parsed = json.loads(raw or "{}")
        except (TypeError, ValueError):
            parsed = {}
        data["has_facts"] = bool(parsed.get("devices"))
    data["created_at_iso"] = versions.iso_from_epoch(data.get("created_at"))
    return data


async def _snapshot_optional(
    request: Request,
    controller: str | None = None,
    site: str | None = None,
) -> Optional[Snapshot]:
    try:
        return await _get_snapshot(request, controller, site)
    except HTTPException:
        return None


@app.get("/api/versions")
async def list_versions(
    request: Request,
    params: DiagramParams = Depends(),
    user: auth.User = Depends(require_user),
):
    try:
        controller_id, requested_site = _scope(request, params.controller, params.site)
    except ControllerConfigError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    snapshot = await _snapshot_optional(request, controller_id, requested_site)
    effective_site = snapshot.site if snapshot else (requested_site or None)
    rows = request.app.state.store.list_versions(effective_site, controller=controller_id)
    current_scope = versions.scope_key(params.filters)
    current_revision = versions.snapshot_revision(snapshot) if snapshot else None
    items = versions.annotate([_summary(row) for row in rows], current_scope, current_revision)
    return {
        "site": effective_site or "",
        "versions": items,
        "current_scope": current_scope,
        "current_scope_label": versions.scope_label(params.filters),
        "current_revision": current_revision,
        "topology_at": snapshot.generated_at.isoformat() if snapshot else None,
        "can_edit": user.can_edit,
        "retention": request.app.state.settings.version_retention,
    }


@app.post("/api/versions", status_code=201)
async def save_version(
    request: Request,
    body: VersionBody,
    user: auth.User = Depends(require_csrf),
):
    settings: Settings = request.app.state.settings
    _require_editor(user)
    try:
        versions.validate_drawio_xml(body.xml, settings.max_version_mb * 1024 * 1024)
    except versions.InvalidDiagram as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    name = versions.version_name(body.name)
    if not name:
        raise HTTPException(status_code=400, detail="Give the saved diagram a name.")
    note = "".join(ch for ch in (body.note or "") if ch.isprintable()).strip()[:500]
    controller_id, _site = _scope(request, body.controller, body.site)
    snapshot = await _get_snapshot(request, controller_id, body.site)
    filters = _filters_from_version(body)
    scope = versions.scope_key(filters)
    record = {
        "id": secrets.token_hex(16),
        "controller": controller_id,
        "site": snapshot.site,
        "site_name": snapshot.site_name,
        "scope": scope,
        "scope_label": versions.scope_label(filters),
        "name": name,
        "note": note,
        "xml": body.xml,
        "facts": json.dumps(facts.snapshot_facts(snapshot)),
        "revision": versions.snapshot_revision(snapshot),
        "topology_at": snapshot.generated_at.isoformat(),
        "created_at": time.time(),
        "created_by": user.id if user.id else None,
        "created_by_name": user.username,
    }
    saved = request.app.state.store.save_version(record)
    pruned = request.app.state.store.prune_versions(
        snapshot.site,
        scope,
        settings.version_retention,
        controller=controller_id,
    )
    return {"version": _summary(saved), "pruned": pruned}


@app.get("/api/versions/{version_id}.drawio")
async def download_version(
    request: Request,
    version_id: str,
    user: auth.User = Depends(require_user),
):
    row = request.app.state.store.get_version(version_id)
    if not row or not _version_visible(user, row):
        raise HTTPException(status_code=404, detail="Version not found.")
    filename = versions.download_name(row["name"])
    return Response(
        content=row["xml"],
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _version_facts(row: dict) -> dict:
    try:
        return json.loads(row.get("facts") or "{}")
    except (TypeError, ValueError):
        return {}


@app.get("/api/versions/{version_id}/diff")
async def version_diff(
    request: Request,
    version_id: str,
    against: str = Query("", max_length=64),
    user: auth.User = Depends(require_user),
):
    """What changed between a saved diagram and either another save or now."""
    store: Store = request.app.state.store
    row = store.get_version(version_id)
    if not row or not _version_visible(user, row):
        raise HTTPException(status_code=404, detail="Version not found.")
    if against:
        other = store.get_version(against)
        if not other or not _version_visible(user, other):
            raise HTTPException(status_code=404, detail="The comparison version was not found.")
        if not _version_facts(other):
            raise HTTPException(
                status_code=422,
                detail=(
                    "The comparison version was saved before change tracking. "
                    "Save a new version to compare against."
                ),
            )
        result = facts.diff(_version_facts(other), _version_facts(row))
        result.update(
            {
                "site": row.get("site_name") or row.get("site") or "",
                "version": _summary(row),
                "against": _summary(other),
                "generated_at": None,
            }
        )
        return result

    try:
        snapshot = await _get_snapshot(
            request,
            row.get("controller") or None,
            row.get("site") or None,
        )
    except HTTPException as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Could not read the current topology: {exc.detail}",
        ) from exc
    result = facts.diff(_version_facts(row), facts.snapshot_facts(snapshot))
    result.update(
        {
            "site": snapshot.site_name,
            "version": _summary(row),
            "against": None,
            "generated_at": snapshot.generated_at.isoformat(),
            "current_revision": versions.snapshot_revision(snapshot),
        }
    )
    return result


@app.get("/api/versions/{version_id}")
async def get_version(
    request: Request,
    version_id: str,
    user: auth.User = Depends(require_user),
):
    row = request.app.state.store.get_version(version_id)
    if not row or not _version_visible(user, row):
        raise HTTPException(status_code=404, detail="Version not found.")
    data = _summary(row)
    data["xml"] = row["xml"]
    return data


@app.delete("/api/versions/{version_id}")
async def delete_version(
    request: Request,
    version_id: str,
    user: auth.User = Depends(require_csrf),
):
    _require_editor(user)
    row = request.app.state.store.get_version(version_id)
    if not row or not _version_visible(user, row):
        raise HTTPException(status_code=404, detail="Version not found.")
    if not request.app.state.store.delete_version(version_id):
        raise HTTPException(status_code=404, detail="Version not found.")
    return {"ok": True}


@app.get("/api/health")
async def health():
    return {"ok": True, "version": __version__}


def _filename(name: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in (name or "topology")).strip("-")
    return f"{safe or 'topology'}.drawio"


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=True)

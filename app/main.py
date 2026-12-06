"""FastAPI entrypoint: UI, diagram endpoints and auth flow."""

from __future__ import annotations

import asyncio
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import __version__, drawio, layout, preview
from app import graph as graph_mod
from app.config import Settings, get_settings
from app.controllers.base import AuthRequired, ControllerError, ControllerStatus
from app.controllers.factory import build_controller
from app.controllers.legacy import LegacyClient
from app.models import Snapshot
from app.store import Store

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class SnapshotCache:
    def __init__(self, ttl: float) -> None:
        self.ttl = max(1.0, float(ttl))
        self.value: Snapshot | None = None
        self.at = 0.0
        self.lock = asyncio.Lock()

    def fresh(self) -> bool:
        return self.value is not None and (time.monotonic() - self.at) < self.ttl

    def store(self, snapshot: Snapshot) -> None:
        self.value = snapshot
        self.at = time.monotonic()

    def clear(self) -> None:
        self.value = None
        self.at = 0.0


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    store = Store(settings.data_dir, settings.secret_key)
    controller = build_controller(settings, store)
    app.state.settings = settings
    app.state.store = store
    app.state.controller = controller
    app.state.cache = SnapshotCache(settings.snapshot_ttl)
    app.state.auth_throttle = AuthThrottle()
    try:
        yield
    finally:
        await controller.close()
        store.close()


app = FastAPI(title="UniMapper", version=__version__, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    nonce = secrets.token_urlsafe(18)
    request.state.csp_nonce = nonce
    response = await call_next(request)
    settings = get_settings()
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        "style-src 'self'; "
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
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024)


class TotpBody(BaseModel):
    code: str = Field(min_length=1, max_length=16)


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
        theme: str = Query("light", pattern="^(light|dark)$"),
    ) -> None:
        self.filters = graph_mod.Filters(
            clients=clients,
            hide_offline=hide_offline,
            unmanaged=unmanaged,
            max_clients=max_clients,
            vlan=vlan,
            labels=labels,
            focus=focus,
        )
        self.theme = theme
        self.force = False


async def _get_snapshot(request: Request, force: bool = False) -> Snapshot:
    cache: SnapshotCache = request.app.state.cache
    if cache.fresh() and not force:
        return cache.value  # type: ignore[return-value]
    async with cache.lock:
        if cache.fresh() and not force:
            return cache.value  # type: ignore[return-value]
        try:
            snapshot = await request.app.state.controller.snapshot()
        except AuthRequired as exc:
            raise HTTPException(status_code=401, detail="auth_required") from exc
        except ControllerError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        cache.store(snapshot)
        return snapshot


def _render(request: Request, snapshot: Snapshot, params: DiagramParams):
    graph = graph_mod.build_graph(snapshot, params.filters)
    layout.layout_graph(graph)
    xml = drawio.emit_drawio(graph)
    return graph, xml


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    settings: Settings = request.app.state.settings
    config = {
        "drawioUrl": settings.drawio_url,
        "embed": settings.drawio_embed,
        "authMode": settings.auth_mode,
        "controller": settings.resolved_controller_url(),
        "version": __version__,
    }
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"config": config, "nonce": getattr(request.state, "csp_nonce", "")},
    )


@app.get("/api/status")
async def status(request: Request):
    settings: Settings = request.app.state.settings
    controller = request.app.state.controller
    try:
        state: ControllerStatus = await controller.status()
    except Exception as exc:  # status must never take the UI down
        state = ControllerStatus(mode=settings.auth_mode, authenticated=False, detail=str(exc))
    return {
        "app": settings.app_name,
        "version": __version__,
        "mode": state.mode,
        "authenticated": state.authenticated,
        "auth_required": not state.authenticated and state.mode == "local",
        "can_login": isinstance(controller, LegacyClient),
        "site": state.site,
        "controller": state.controller,
        "detail": state.detail,
        "drawio_url": settings.drawio_url,
        "embed": settings.drawio_embed,
    }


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
async def login(request: Request, body: LoginBody):
    controller = request.app.state.controller
    if not isinstance(controller, LegacyClient):
        raise HTTPException(status_code=400, detail="Login is only used when AUTH_MODE=local.")
    throttle, key = _auth_throttle(request)
    result = await controller.login(body.username, body.password)
    if result.status == "ok":
        throttle.reset(key)
        request.app.state.cache.clear()
    elif result.status == "failed":
        throttle.fail(key)
    return {"status": result.status, "message": result.message}


@app.post("/api/auth/totp")
async def submit_totp(request: Request, body: TotpBody):
    controller = request.app.state.controller
    if not isinstance(controller, LegacyClient):
        raise HTTPException(status_code=400, detail="Login is only used when AUTH_MODE=local.")
    throttle, key = _auth_throttle(request)
    result = await controller.submit_totp(body.code.strip())
    if result.status == "ok":
        throttle.reset(key)
        request.app.state.cache.clear()
    elif result.status == "failed":
        throttle.fail(key)
    return {"status": result.status, "message": result.message}


@app.get("/api/diagram")
async def diagram(request: Request, params: DiagramParams = Depends(), refresh: bool = Query(False)):
    snapshot = await _get_snapshot(request, force=refresh)
    graph, xml = _render(request, snapshot, params)
    return {
        "xml": xml,
        "stats": graph.stats,
        "warnings": graph.warnings,
        "width": round(graph.width),
        "height": round(graph.height),
        "site": snapshot.site_name,
        "generated_at": snapshot.generated_at.isoformat(),
    }


@app.get("/api/diagram.drawio")
async def download(request: Request, params: DiagramParams = Depends(), refresh: bool = Query(False)):
    snapshot = await _get_snapshot(request, force=refresh)
    _graph, xml = _render(request, snapshot, params)
    filename = _filename(snapshot.site_name or snapshot.site)
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/preview.svg")
async def preview_svg(request: Request, params: DiagramParams = Depends(), refresh: bool = Query(False)):
    snapshot = await _get_snapshot(request, force=refresh)
    graph, _xml = _render(request, snapshot, params)
    return Response(
        content=preview.emit_svg(graph, theme=params.theme),
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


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

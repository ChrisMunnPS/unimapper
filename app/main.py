"""FastAPI entrypoint: UI, diagram endpoints and auth flow."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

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


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    store = Store(settings.data_dir, settings.secret_key)
    controller = build_controller(settings, store)
    app.state.settings = settings
    app.state.store = store
    app.state.controller = controller
    app.state.cache = SnapshotCache(settings.snapshot_ttl)
    try:
        yield
    finally:
        await controller.close()
        store.close()


app = FastAPI(title="UniMapper", version=__version__, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


class LoginBody(BaseModel):
    username: str
    password: str


class TotpBody(BaseModel):
    code: str


class DiagramParams:
    def __init__(
        self,
        clients: str = Query("wired", pattern="^(all|wired|none)$"),
        hide_offline: bool = Query(True),
        unmanaged: bool = Query(True),
        max_clients: int = Query(60, ge=0, le=500),
        vlan: Optional[int] = Query(None),
        labels: str = Query("ports", pattern="^(ports|speeds|none)$"),
        focus: str = Query(""),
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
        context={"config": config},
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


@app.post("/api/auth/login")
async def login(request: Request, body: LoginBody):
    controller = request.app.state.controller
    if not isinstance(controller, LegacyClient):
        raise HTTPException(status_code=400, detail="Login is only used when AUTH_MODE=local.")
    result = await controller.login(body.username, body.password)
    if result.status == "ok":
        request.app.state.cache.clear()
    return {"status": result.status, "message": result.message}


@app.post("/api/auth/totp")
async def submit_totp(request: Request, body: TotpBody):
    controller = request.app.state.controller
    if not isinstance(controller, LegacyClient):
        raise HTTPException(status_code=400, detail="Login is only used when AUTH_MODE=local.")
    result = await controller.submit_totp(body.code.strip())
    if result.status == "ok":
        request.app.state.cache.clear()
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
        content=preview.emit_svg(graph),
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

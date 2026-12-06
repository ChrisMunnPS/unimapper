# UniMapper

Automatic, editable [draw.io](https://www.drawio.com/) diagrams from a Ubiquiti UniFi Network controller.

UniMapper pulls devices, uplinks, port tables, PoE state, LLDP neighbours and clients, lays the topology out automatically, and emits a native `.drawio` file. It can also embed the draw.io editor in the page — either **app.diagrams.net** or a **self-hosted** `jgraph/drawio` instance.

The app ships with a demo site, so it runs before you connect anything.

![pipeline](https://img.shields.io/badge/pipeline-UniFi%20API%20%E2%86%92%20graph%20%E2%86%92%20draw.io-0b5fff)

## Quick start (demo)

```powershell
cd UniMapper
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. No controller is required in demo mode.

Or with Docker (app + local draw.io):

```powershell
docker compose up --build
```

- UniMapper: <http://localhost:8000>
- draw.io: <http://localhost:8080>

## Connecting a controller

Copy `.env.example` to `.env` and pick an auth mode.

| Mode | Best for | Auth | Topology fidelity |
|---|---|---|---|
| `demo` | Trying it out | none | sample data |
| `local` | Most installs | local user/password, optional TOTP | full: ports, uplinks, LLDP, PoE |
| `apikey` | Automation / no 2FA | `X-API-KEY` | inventory; link data depends on firmware |

**`local`** uses the private Network web API. That is the only place that reliably exposes `port_table`, `uplink`, `lldp_table` and PoE. A dedicated **read-only local admin** is recommended.

```env
AUTH_MODE=local
CONTROLLER_URL=https://192.168.1.1
UNIFI_SITE=default
ALLOW_INSECURE_TLS=true
UNIFI_USERNAME=unimapper
UNIFI_PASSWORD=...
```

If the account has 2FA enabled, the UI asks for a code and keeps the resulting session cookie (encrypted at rest). For unattended refresh you can set `UNIFI_TOTP_SECRET`; treat that as a shared secret and prefer Docker secrets in production.

**`apikey`** uses the official integration API (`/proxy/network/integration/v1`). Create a key under **Network → Settings → Control Plane → Integrations**. Some firmware versions do not return uplink/port data through this API; UniMapper shows a warning and you should switch to `local` for full topology.

```env
AUTH_MODE=apikey
CONTROLLER_URL=https://192.168.1.1
UNIFI_API_KEY=...
```

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `AUTH_MODE` | `demo` | `demo`, `local`, `apikey` |
| `CONTROLLER_URL` | — | `https://host` (scheme optional) |
| `UNIFI_SITE` | `default` | site name, description or id |
| `ALLOW_INSECURE_TLS` | `true` | allow self-signed console certs |
| `UNIFI_API_KEY` | — | apikey mode |
| `UNIFI_USERNAME` / `UNIFI_PASSWORD` | — | local mode; enables silent re-login |
| `UNIFI_TOTP_SECRET` | — | optional base32 secret for unattended TOTP |
| `DRAWIO_URL` | `https://embed.diagrams.net` | must be reachable **from the browser** |
| `DRAWIO_EMBED` | `true` | set `false` for download-only + SVG preview |
| `DATA_DIR` | `./data` | SQLite session store and generated key |
| `SNAPSHOT_TTL` | `45` | seconds to cache controller inventory |
| `SECRET_KEY` | — | optional Fernet key for the session store |

## Using it

- **Clients** — none, wired only, or all; capped by *Max clients*.
- **Edge labels** — port number + speed + PoE, speed only, or none.
- **VLAN** — filters clients to a VLAN.
- **Hide offline** — removes offline devices/clients.
- **LLDP neighbours** — dashed unmanaged nodes for non-UniFi gear.
- **Focus** — keeps the path from the gateway to a device/client plus everything below it. Great for tracing one run.

Buttons:

- **Download .drawio** — plain, uncompressed XML (diffable in git).
- **Export PNG from draw.io** — asks the embedded editor to export `xmlpng`.
- **Refresh inventory** — bypasses the snapshot cache.

When `DRAWIO_EMBED=false`, the page shows a server-rendered SVG preview instead of the editor.

### Embedding notes

- The iframe URL must be reachable from the **browser**, not from the app container. With compose on the same host, `http://localhost:8080` is correct; inside the app container, `drawio` is not.
- An HTTPS UniMapper page cannot iframe an HTTP draw.io (mixed content). Put both behind the same reverse proxy, or use `https://embed.diagrams.net`.
- Self-hosted drawio is just `docker run -p 8080:8080 jgraph/drawio`; the embed protocol (`?embed=1&proto=json`) works the same as the cloud service.
- If you expose UniMapper beyond localhost, put authentication in front of it. It can read network configuration and holds a controller session.

## What the diagram contains

- Internet cloud → gateway(s), then switches/APs/PDUs/NVRs in uplink order.
- **Port-accurate switch panels**: one tick per port, coloured green (up), amber (PoE), purple (SFP/fiber), grey (down). Edges anchor to the actual port position.
- Uplink labels with port, speed and PoE; dashed blue for wireless mesh, dotted grey for LLDP.
- Clients as small cards attached to their switch port or AP.
- Device tooltips with model, firmware, MAC, tags and online state.

All shapes are native draw.io primitives (no external images or stencil libraries), so files are self-contained and editable.

## Project layout

```
app/
  main.py            FastAPI routes, snapshot cache, auth endpoints
  config.py          environment settings
  store.py           encrypted SQLite key/value store
  models.py          Device/Port/Client/Graph types
  collect.py         raw UniFi payload normalisation
  controllers/       demo, local (legacy + TOTP), apikey (integration)
  graph.py           topology build + filters + focus
  layout.py          deterministic layered tree layout
  drawio.py          .drawio XML emitter (port panels, anchors, styles)
  preview.py         server-rendered SVG preview
  panels.py          shared panel geometry
  templates/         UI shell
  static/            CSS + embed handshake JS
tests/
```

## API

| Endpoint | Purpose |
|---|---|
| `GET /` | UI |
| `GET /api/status` | mode, auth state, site, controller |
| `POST /api/auth/login` | `{username,password}` → `ok` or `totp_required` |
| `POST /api/auth/totp` | `{code}` to finish a 2FA login |
| `GET /api/diagram` | `{xml, stats, warnings}` for current filters |
| `GET /api/diagram.drawio` | download the XML |
| `GET /api/preview.svg` | server-rendered preview |
| `GET /api/health` | liveness |

Diagram query parameters: `clients=all|wired|none`, `labels=ports|speeds|none`, `hide_offline`, `unmanaged`, `max_clients`, `vlan`, `focus`, `refresh`.

## Tests

```powershell
python -m unittest discover -s tests -v
```

The core pipeline (normalisation, graph/filters/focus, layout, XML and SVG) is dependency-free and covered by these tests.

## Known limitations / next steps

- The legacy API is undocumented and can change between releases; keep the adapter isolated.
- One controller and one site per instance.
- One physical page per diagram. VLAN/WLAN/client pages and building groups are next.
- Layout is a tidy tree; redundant links are drawn but do not influence ranking. ELK is a drop-in upgrade behind `layout.py`.
- Diagram edits are not persisted server-side: they live in the browser session. **Download .drawio** captures the current editor XML, so export before closing the tab.
- Icons are generic primitives, not Ubiquiti trademarks. A custom stencil pack can be added later.
- Client limits keep large sites readable; aggregation nodes are planned.

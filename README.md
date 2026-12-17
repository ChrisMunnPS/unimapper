# UniMapper

**UniFi topology diagrams for draw.io** — automatic, local-first, natively editable.

[![CI](https://github.com/ChrisMunnPS/unimapper/actions/workflows/ci.yml/badge.svg)](https://github.com/ChrisMunnPS/unimapper/actions/workflows/ci.yml)
![version](https://img.shields.io/badge/version-0.16.0-16a34a)
![pipeline](https://img.shields.io/badge/pipeline-UniFi%20API%20%E2%86%92%20graph%20%E2%86%92%20draw.io-0b5fff)
![python](https://img.shields.io/badge/python-3.12%2B-3776ab?logo=python&logoColor=white)
![docker](https://img.shields.io/badge/docker-compose-2496ed?logo=docker&logoColor=white)
![license](https://img.shields.io/badge/license-personal%20%2F%20non--commercial-orange)

## 💡 Executive summary

UniMapper turns a Ubiquiti UniFi Network controller into an **editable draw.io diagram of the whole site**. It is not a general-purpose network mapper: it reads one UniFi controller, works out how everything connects, and writes the result as a native `.drawio` file you can open, edit and share.

- **Zero drawing by hand.** Devices, uplinks, switch port tables, PoE state, LLDP neighbours and clients are collected from the controller and laid out automatically.
- **More than a picture.** The diagram knows which switch port a device uses, shows port-level VLAN/trunk/LAG/STP detail, and adds VLAN, Wi-Fi, Locations and Clients pages to the same file.
- **Built to hand over.** Generate a branded site report, a printable PDF, an inventory CSV handover pack, saved diagram versions with "what changed" diffs, or expiring read-only share links with address redaction.
- **Safe to try first.** It runs in demo mode with no controller at all, and the sign-in dialog offers a one-click **Open guest demo** (`guest` / `guest`) read-only tour of the sample site.
- **Local-first by default.** The app binds to loopback, embeds no vendor artwork, keeps credentials and controller sessions encrypted at rest, and sends nothing to a third party unless you explicitly enable a remote draw.io editor.

## 🖼️ Example screenshots

All examples use the built-in demo dataset (shown here in the dark theme with the local draw.io editor). Each image below notes what the screen is demonstrating.

### 🗺️ Topology workspace

![UniMapper topology workspace](docs/screenshots/topology.png)

The main workspace for the demo site: the internet gateway, UDM Pro, core/office switches, access points, PoE switch and clients are arranged as a clean layered topology in the embedded editor. The left sidebar shows live **WAN health** and a **Summary**; filters control clients, edge labels, ports on cards, VLAN, offline hiding, LLDP, legend, redaction and focus. Device cards carry their model, IP and uplink port, switch panels show per-port state, and tabs below the canvas switch between **Topology**, **VLANs**, per-VLAN pages, **Wi-Fi**, **Locations** and **Clients**. Notice the **Guest demo** badge at the top and disabled saved/shared controls: guests are read-only.

### 🧩 VLAN overview

![UniMapper VLAN overview page](docs/screenshots/vlans.png)

The **VLANs** page answers "which VLANs exist and where do they live?" Each VLAN card shows its id, name, subnet and client count, and links fan out to the switches, access points and other devices that carry it. Access and trunk relationships are drawn as distinct links, so you can see at a glance that, for example, IoT or Guest networks only reach specific devices rather than the whole fleet.

### 🔌 Per-VLAN detail

![UniMapper VLAN 1 detail page](docs/screenshots/vlan1.png)

Every busy VLAN gets its own page. This **VLAN 1** drill-down contains the VLAN summary and the devices and SSIDs participating in it, with the wired clients attached to the core switch grouped under their switch ports. It is a focused view for documenting or troubleshooting one network segment without the noise of the rest of the topology.

### 🏢 Nested Locations containers

![UniMapper Locations page with building and rack containers](docs/screenshots/locations.png)

The **Locations** page uses your UniFi device tags (`building:HQ`, `rack:Core`, and so on) to nest real draw.io containers: devices sit inside their rack, racks sit inside their building, and devices without a rack tag sit directly in the building. Containers use parent-relative geometry, so dragging a building or rack in draw.io moves everything inside it.

### 📋 Branded site report

![UniMapper site report](docs/screenshots/report.png)

The **Site report** is a client-ready handover document built from the same snapshot as the diagram: a health score with grade, plain-language executive summary, fleet-health charts (devices, client mix, firmware, PoE budget), prioritised recommendations, WAN health, networks and VLANs, Wi-Fi SSIDs, firewall rules, device and client inventories, and the full support-checks table. Print it to PDF, download standalone HTML or Markdown, or refresh the underlying controller data directly from the report.

## 🔬 Technical overview

UniMapper is a Python 3.12+ FastAPI application backed by SQLite. The pipeline is deliberately split so each stage is testable without a live controller:

- **Ingest** — a controller adapter normalises the UniFi legacy API (`local` mode, with optional TOTP), the local API-key path, or the official integration API fallback into a single `Snapshot`. The built-in `demo` adapter returns the sample dataset. Legacy endpoints queried include devices, ports, uplinks, LLDP, clients, networks, WLANs, firewall rules, health, and upgrade metadata; sections the firmware does not expose are omitted.
- **Model and filters** — snapshots become a topology graph with alias-first client labels (UniFi alias, then DHCP hostname, then MAC), aggregation of overflow clients, device hide/collapse rules, VLAN filtering, focus paths and a topology fingerprint used for version drift.
- **Layout** — a deterministic ranked, layered layout orders devices from the gateway down, reduces crossings with barycentre sweeps and adjacent swaps, centres parents over children, wraps wide layers into rows, and keeps redundant-link branches in place.
- **Emit** — `drawio.py` writes a plain, uncompressed, multi-page `mxfile` using native shapes, parent-relative container geometry, port-accurate switch panels anchored to real port positions, and optional embedded icon data URIs. `preview.py` renders the same topology as a server-side SVG preview; the legend and panel geometry are shared between both renderers.
- **Deliverables** — the same snapshot and filters feed the branded HTML/Markdown report, the in-memory handover zip (diagram, SVG, report, CSVs, metadata), redacted expiring share links, and saved versions with diffing. Redaction masks IPv4 addresses, MAC addresses and client aliases/hostnames while keeping device names, models, ports and VLANs readable.
- **Runtime and security** — local accounts (`admin` / `editor` / `viewer`) with PBKDF2-SHA256 passwords, hashed session tokens in `HttpOnly` cookies, per-session CSRF tokens, server-side role enforcement, encrypted controller cookies, strict CSP/security headers, and a hard-scoped **guest demo** session. `APP_AUTH=local` is the default; the app binds to `127.0.0.1` unless configured otherwise.
- **Operations** — Docker image on `python:3.13-slim` with `iputils-ping` for the optional keepalive worker; SQLite in `DATA_DIR` holds sessions, accounts, saved versions and shares; controller inventory is cached in memory for 45 seconds by default.

## 🚀 Quick start (demo)

```powershell
cd UniMapper
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. No controller is required in demo mode. The first visit asks you to create the administrator account (`APP_AUTH=local`). After setup, the sign-in dialog also offers **Open guest demo** (`guest` / `guest`) so you can explore the sample site without creating an account.

The Python app binds to `127.0.0.1` by default. Set `HOST=0.0.0.0` only when you intend to expose it, preferably behind HTTPS and an authenticating reverse proxy.

Or with Docker (app + local draw.io):

```powershell
docker compose up --build
```

- UniMapper: <http://localhost:8000>
- draw.io: <http://localhost:8080>

Compose maps both ports to loopback. Change the `ports:` entries if you need LAN access.

The Python app defaults to **download + SVG preview**, so no topology leaves the host. Compose starts the bundled draw.io container and enables the embedded editor. To use the cloud editor, set `DRAWIO_URL=https://embed.diagrams.net` and `DRAWIO_EMBED=true` only if you accept that the diagram is sent to diagrams.net.

## 🔌 Connecting a controller

Copy `.env.example` to `.env` and pick an auth mode.

| Mode | Best for | Auth | Topology fidelity |
|---|---|---|---|
| `demo` | Trying it out | none | sample data |
| `local` | Most installs | local user/password, optional TOTP | full: ports, uplinks, LLDP, PoE |
| `apikey` | Automation / no 2FA | `X-API-KEY` | full when the firmware accepts keys on the legacy API; inventory otherwise |

Local API keys require a **UniFi OS 4.x console running UniFi Network 9.0.114 or newer**. Older consoles (for example UniFi OS 3.0.2) have no Integrations screen and reject every key with `401 Unauthorized`; use `local` mode there, or update the console first. A key created at [unifi.ui.com](https://unifi.ui.com) → **Settings → API Keys** is a **Site Manager** cloud key and will not authenticate against a local console.

**`local`** uses the private Network web API. That is the only place that reliably exposes `port_table`, `uplink`, `lldp_table` and PoE. A dedicated **read-only local admin** is recommended.

```env
AUTH_MODE=local
CONTROLLER_URL=https://192.168.1.1
UNIFI_SITE=default
ALLOW_INSECURE_TLS=true   # only for a self-signed console certificate
UNIFI_USERNAME=unimapper
UNIFI_PASSWORD=...
```

If the account has 2FA enabled, the UI asks for a code and keeps the resulting session cookie (encrypted at rest). Enter the **6-digit** code from your authenticator; a display like `123 456` (3+3) is exactly six digits, and the space or dash is ignored. For unattended refresh you can set `UNIFI_TOTP_SECRET`; treat that as a shared secret and prefer Docker secrets in production.

**`apikey`** creates a key under **Network → Settings → Control Plane → Integrations**. The console must run **UniFi OS 4.x with UniFi Network 9.0.114 or newer**; older consoles have no Integrations screen and return `401` for every key. UniMapper first tries the private `/proxy/network/api/...` endpoints with `X-API-KEY`; on firmware that accepts the key there, you get the same port/uplink/LLDP/PoE detail as `local` without storing a password. If the key is rejected, it falls back to the official integration API, which may be inventory-only, and shows a warning.

```env
AUTH_MODE=apikey
CONTROLLER_URL=https://192.168.1.1
ALLOW_INSECURE_TLS=true   # only for a self-signed console certificate
UNIFI_API_KEY=...
```

## 🧭 Multiple controllers and sites

A single `CONTROLLER_URL` keeps working exactly as before. To watch more than
one console, or to switch between the sites on one console, create
`DATA_DIR/controllers.json` (`/data/controllers.json` in Docker). The file is
never committed; `controllers.example.json` shows the shape.

```json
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
```

- `id` is the stable key used by saved versions and the API; `name` is what the
  selector shows. Both are optional, but ids must be unique.
- `auth_mode` is `demo`, `local` or `apikey`. If omitted, it is inferred from
  whether credentials are present, then from the global `AUTH_MODE`.
- Use `api_key_env`, `username_env`, `password_env` and `totp_secret_env` to
  keep secrets in the environment. Inline fields also work.
- `site` is the site to open first. Omit it to use the controller's first site.
- `sites` is an optional allow-list of site ids/names to hide the rest.

The sidebar then shows a **Controller** picker (when there is more than one) and
a **Site** picker. Switching either reloads the diagram, saved versions, device
filters and report for that scope. The selection is remembered per browser.
Changing `controllers.json` needs an app restart.

The `local` mode still supports the interactive UniFi username/password/TOTP
login per controller; API-key controllers skip that dialog.

## ⚙️ Configuration

| Variable | Default | Notes |
|---|---|---|
| `HOST` | `127.0.0.1` | bind address; `0.0.0.0` only behind HTTPS/auth |
| `PORT` | `8000` | listen port |
| `APP_AUTH` | `local` | `local` accounts in `DATA_DIR`, or `off` for trusted loopback |
| `SESSION_HOURS` | `12` | idle session lifetime |
| `SESSION_MAX_DAYS` | `7` | absolute session lifetime |
| `COOKIE_SECURE` | `auto` | `auto` sets `Secure` on HTTPS, or force `true`/`false` |
| `VERSION_RETENTION` | `50` | saved versions kept per controller + site + filter scope |
| `MAX_VERSION_MB` | `8` | maximum `.drawio` upload size |
| `REPORT_COMPANY` | — | company name on report covers, footers and handover packs |
| `REPORT_PREPARED_BY` | — | "Prepared by" line on reports and handover packs |
| `REPORT_LOGO` | — | path or URL to a logo embedded in reports (licence it yourself) |
| `AUTH_MODE` | `demo` | `demo`, `local`, `apikey` |
| `CONTROLLER_URL` | — | `https://host` (scheme optional) |
| `UNIFI_SITE` | `default` | first site when `CONTROLLERS_FILE` is not used |
| `CONTROLLERS_FILE` | `DATA_DIR/controllers.json` | optional multi-controller file |
| `ALLOW_INSECURE_TLS` | `false` | explicitly allow self-signed console certs |
| `UNIFI_API_KEY` | — | apikey mode |
| `UNIFI_USERNAME` / `UNIFI_PASSWORD` | — | local mode; enables silent re-login |
| `UNIFI_TOTP_SECRET` | — | optional base32 secret for unattended TOTP |
| `DRAWIO_URL` | `http://localhost:8080` | must be reachable **from the browser** |
| `DRAWIO_EMBED` | `false` | opt in to the editor; Docker Compose enables the local container |
| `DATA_DIR` | `./data` | SQLite session store and generated key |
| `ICONS_DIR` | `DATA_DIR/icons` | optional folder of device artwork (see below) |
| `ICON_MAX_KB` | `2048` | largest icon file that will be embedded |
| `SNAPSHOT_TTL` | `45` | seconds to cache controller inventory |
| `CLIENT_PING_ENABLED` | `false` | optional keepalive pings to offline wired clients |
| `CLIENT_PING_INTERVAL` | `300` | seconds between keepalive cycles |
| `CLIENT_PING_TIMEOUT` | `2` | seconds per echo request |
| `CLIENT_PING_LIMIT` | `200` | maximum clients pinged per cycle |
| `SECRET_KEY` | — | optional high-entropy secret for the session store |

## 🖱️ Using it

- **Clients** — none, wired only, or all; capped by *Max clients*.
- **Edge labels** — speed + PoE (ports on cards), speed only, or none.
- **Ports on cards** — on by default: each device shows its uplink port next to its IP, and wired clients show their switch port, keeping connection lines clean. Turn it off to put port numbers back on the lines.
- **VLAN** — filters clients to a VLAN.
- **Hide offline** — removes offline devices/clients.
- **LLDP neighbours** — dashed unmanaged nodes for non-UniFi gear.
- **Devices & ports** — untick a device to hide it and its downstream subtree. For a busy switch port (a VM host, for example), set its clients to **Show**, **Collapse** (one summary card with a client count) or **Hide**. This keeps a rack of LXC containers from dominating the canvas. The picker also labels trunk, LAG, STP-blocked and disabled ports so you can spot the busy or unexpected ones before filtering.
- **Focus** — keeps the path from the gateway to a device/client plus everything below it. Great for tracing one run, and it matches a client's alias or DHCP hostname as well as the displayed label and MAC.
- **Legend** — the diagram carries a theme-aware key for link media, wireless/LLDP dashes, switch port states and port roles (trunk, access VLAN, LAG, STP blocked, disabled). Turn it off when you want a bare drawing.
- **Redact** — masks IPv4 addresses, MAC addresses and client aliases/hostnames across the diagram itself, the on-screen report, SVG/PNG previews, downloads and the handover pack. Placeholders are stable in the view, so ports and links remain readable. Use it before screen-sharing, screenshots or sending a diagram to someone outside the operations team. The header shows a **Redacted view** badge while it is on.
- **Pages** — the `.drawio` file contains the **Topology** page plus **VLANs**, per-VLAN, **Wi-Fi**, **Locations** and **Clients** pages when the controller exposes that data. The VLAN overview maps each VLAN to the switches that carry it (access vs trunk ports); each of the busiest VLANs also gets its own page with its devices, SSIDs and clients (up to 24 clients listed, then a summary that points at the Clients page). Wi-Fi pages map SSIDs to the APs serving them, Locations nests device cards in racks inside buildings, and the Clients page is a complete inventory grid that ignores the max-clients limit.
- **Layout** — a deterministic layered layout ranks the topology from the gateway down, orders each layer with barycentre sweeps and adjacent swaps to keep related branches together and minimise crossings, then centres parents over their children. Wide client fan-outs wrap into extra rows rather than stretching the sheet sideways. Redundant links are drawn and also pull their branches into place, so a dual-homed device no longer lands on the far side of the diagram. The same filters always produce the same geometry.
- **Theme** — the sun/moon button switches light/dark; the first visit follows the OS preference and the choice is stored in `localStorage`.
- **Live** — off by default; choose 30 seconds, 1 minute or 5 minutes to refresh for a NOC display. The header shows the last update and the next refresh, pauses while the tab is hidden, and calls out devices that appeared, went offline, came back or disappeared since the previous tick. The choice is remembered per browser.

Buttons:

- **Test connection** — runs an in-app checklist for the selected controller: auth mode, session/API key, transport and TLS, visible sites, inventory counts, artwork and the next step. It never prints credentials.
- **Download .drawio** — plain, uncompressed XML (diffable in git), with Topology, VLAN, Wi-Fi, location and client pages.
- **Download handover pack** — one zip with the multi-page diagram, SVG preview, branded report (HTML + Markdown), inventory CSVs and a metadata JSON file.
- **Share read-only link** — creates a stable, expiring link to a redacted snapshot with its own public page (see below).
- **Export PNG from draw.io** — asks the embedded editor to export `xmlpng`.
- **Refresh inventory** — bypasses the snapshot cache.

The sidebar also shows a live **Summary** of the current diagram: device and client counts, links, unmanaged neighbours, the device mix by family, wired/Wi-Fi split, VLAN/trunk/LAG/STP/disabled port counts and how many clients are collapsed or hidden. A **WAN** panel above it surfaces the controller's WAN health — status, ISP, public address, latency, throughput and uptime — and hides fields the controller does not report. The **Internet** node on the diagram shows the WAN address and latency, with a health-tinted cloud.

With `DRAWIO_EMBED=false` (the code default) the page shows a server-rendered SVG preview instead of the editor. Turn the embed on only for a local draw.io container or a cloud editor you trust with the topology.

### 📐 Embedding notes

- The iframe URL must be reachable from the **browser**, not from the app container. With compose on the same host, `http://localhost:8080` is correct; inside the app container, `drawio` is not.
- An HTTPS UniMapper page cannot iframe an HTTP draw.io (mixed content). Put both behind the same reverse proxy, or use `https://embed.diagrams.net`.
- Self-hosted drawio is just `docker run -p 8080:8080 jgraph/drawio`; the embed protocol (`?embed=1&proto=json`) works the same as the cloud service.
- If you expose UniMapper beyond localhost, put authentication in front of it. It can read network configuration and holds a controller session.

## 👤 Accounts and saved diagrams

UniMapper keeps its own local accounts, separate from the UniFi controller login.

- On a fresh install the browser opens **Create the first administrator** before anything else. Setup only succeeds while the users table is empty.
- Roles are **admin** (manage accounts, save/delete), **editor** (save/delete) and **viewer** (open/download).
- **Guest demo** is a built-in read-only account with username `guest` and password `guest`. The login dialog has an **Open guest demo** button, and the account menu shows **Exit guest demo** to return to the sign-in dialog and switch to a real account. A guest session is persisted like any other account, always reads the sample demo controller and can only pick the demo sites (`Default (Demo)` and `Branch (Demo)`). It cannot see configured controllers, real sites, saved versions or shared links, cannot sign in to a controller, and cannot save, delete, share or manage accounts. The username `guest` and controller id `guest-demo` are reserved, and the hidden session owner never appears in the account list or setup checks.
- Sessions are random tokens hashed in SQLite, stored in an `HttpOnly`, `SameSite=Lax` cookie. Every mutation also needs a per-session CSRF token.
- Passwords are PBKDF2-HMAC-SHA256 with 600,000 iterations and at least 12 characters.

Saved versions keep the **edited draw.io XML** plus the filters and the topology fingerprint it was exported from:

- **Save current diagram** stores the live generated diagram, or the edited canvas when the embedded editor is connected.
- **Upload edited .drawio** imports a file you edited in diagrams.net (8 MB limit by default). DTDs and entity declarations are rejected.
- **Load / Download / Compare / Delete** act on individual versions; viewers can load and download but not change anything.
- **Compare** shows what changed since a save: devices, clients, networks, SSIDs and health, grouped by kind. It compares against the current topology, or two saved versions against each other. Older saves made before change tracking are labelled instead of being guessed at.
- Each row shows **Latest**, **Up to date** or **Topology changed**. "Topology changed" means the controller's devices, ports or clients differ from when that version was saved.
- Versions are trimmed per controller + site + filter scope to `VERSION_RETENTION`, so saving often does not grow the database without bound.

`APP_AUTH=off` skips the app login and is only sensible on a trusted loopback. Set `APP_AUTH=local` (the default) whenever more than one person can reach the port.

## 🔗 Read-only share links

**Share read-only link** snapshots the current diagram and report into a bearer link under `/share/<token>`:

- Anyone with the link can view the diagram and (optionally) the report **without an account**; no other UniMapper data is exposed.
- Links expire after 1, 7, 30 or 90 days and can be revoked immediately from **Shared links**. Revoked or expired links return `410`.
- **Hide IPs, MACs and client names** is on by default. The redacted copy replaces IPv4 addresses, MAC addresses and client aliases/hostnames with stable placeholders while keeping device names, models, uplinks, ports and VLANs readable. Turn it off only for recipients who are allowed to see the full inventory.
- The public page offers **Download .drawio**, the branded report HTML and Markdown.
- Tokens are signed with the store key; only a hash of the token signature is checked server-side and the database holds no plaintext bearer secret.

## 📦 Handover pack

**Download handover pack** builds a zip in memory (nothing is written to disk) containing:

- `<site>-topology.drawio` — the editable diagram for the current filters.
- `<site>-topology.svg` — a scalable preview.
- `<site>-report.html` and `<site>-report.md` — the branded whole-site report.
- `devices.csv`, `clients.csv`, `networks.csv`, `wlans.csv` — Excel-friendly UTF-8 inventories.
- `metadata.json` — app version, controller, generation time, revision, counts and branding.
- `README.txt` — contents and a short confidentiality reminder.

Reports use `REPORT_COMPANY`, `REPORT_PREPARED_BY` and `REPORT_LOGO` when set; a local logo file is embedded as a data URI so the HTML stays self-contained.

## 📋 Site report

**Open site report** builds a client-ready handover document from the same snapshot as the diagram. It is available to every signed-in role, because it only exposes information those people can already see in the diagram and its tooltips. It ignores the diagram filters and always covers the whole site.

- **Cover and assessment** — site name, generation time, controller/mode, a 0–100 health score with grade, and a plain-language executive summary. A contents bar links to every section in the in-app view.
- **Fleet health charts** — device online state, wired/Wi-Fi client mix, firmware status and PoE draw against budget as theme-aware SVG and CSS charts that print cleanly.
- **Recommendations** — findings grouped into high, medium and low priority, with affected device or SSID names, so the next person knows what to fix first.
- **Health and WAN** — subsystem state, WAN address, ISP, latency and throughput as reported by the controller.
- **Networks and VLANs** — purpose, subnet, gateway, DHCP range, DNS servers and domain per network.
- **Wi-Fi SSIDs** — state, security mode, band, network/VLAN, guest and hidden flags, MAC filtering and clients per SSID.
- **Firewall rules** — enabled/disabled state, action, scope, protocol, source, destination, ports and description. Zone-based policies are included where the controller exposes them.
- **Device inventory** — model, IP, MAC, online state, firmware (including available updates), uptime, CPU/RAM load, temperature, uplink, port usage, PoE draw against budget, port errors/drops and tags.
- **Client inventory** — display name (alias first, then hostname), IP, MAC, wired/Wi-Fi, the switch port or AP it uses, network, VLAN, SSID and signal.
- **Support checks** — the full findings table: offline devices, firmware updates, high temperatures, nearly full PoE budgets, open or WEP Wi-Fi, incomplete DHCP ranges and disabled firewall rules.

**Print / PDF** uses your browser's print dialog with a dedicated cover page, print-specific chart sizing, repeating table headers and page-break rules. **Download HTML** produces a standalone, self-contained page, and **Download Markdown** gives you a diffable text version for tickets or wikis. All three routes require a signed-in session.

Set `REPORT_COMPANY`, `REPORT_PREPARED_BY` and `REPORT_LOGO` to brand the cover and footer; the logo is embedded so the downloaded HTML stays self-contained.

Legacy controllers are asked for `wlanconf`, `firewallrule`, `firewallgroup`, `firewallzone`, `firewallpolicy`, `stat/health` and `portconf`; a firmware that does not expose one of them simply leaves that section empty. Health metrics come from `stat/device` (`system-stats`, `temperatures`, `total_max_power`, `total_used_power`, `upgradable` and `upgrade_to_firmware`) and are shown only when the model reports them. The integration API is best-effort here, so use `AUTH_MODE=local` for complete Wi-Fi, firewall and health detail.

## 🗺️ What the diagram contains

- Internet cloud → gateway(s), then switches/APs/PDUs/NVRs in uplink order.
- **Port-accurate switch panels**: one tick per port, coloured green (up), amber (PoE), purple (SFP/fiber), grey (down). Edges anchor to the actual port position.
- **Switching detail on the ports**: trunks carry a blue cap, access ports show a VLAN colour band, LAG members carry a teal band, STP-blocked ports get a red outline and disabled ports are dashed/greyed. Uplink edges inside a LAG are thicker and teal; an STP-blocked uplink is dashed red.
- Uplink labels with port, speed, PoE and LAG name; dashed blue for wireless mesh, dotted grey for LLDP.
- Clients as small cards attached to their switch port or AP. The client's **UniFi alias** (the `name` shown in the UniFi client list) wins over the DHCP hostname; the hostname is used only when no alias is set. This keeps labels meaningful when the controller reuses an address and shows a stale DHCP hostname. If two separate MAC addresses still share a display name (a VM and a physical box, or a stale controller record), each label gets a short IP or MAC suffix and a warning explains that they are separate MAC addresses and that a controller can hold a stale DHCP hostname for a reused address.
- **Aggregation instead of dropping clients**: once the max-clients limit is reached, the remaining clients collapse into one card per switch port (or per AP), labelled with the count and VLANs. The Clients page still lists every client individually.
- A theme-aware legend for link media, wireless/LLDP dashes, port states and port roles (optional).
- Device tooltips with model, firmware, MAC, load, temperature, PoE draw, update state, tags, port-role counts and online state.
- **Additional draw.io pages** built from the same snapshot and filters: **VLANs** (VLAN → device access/trunk counts), **Wi-Fi** (SSID → serving APs with client counts), **Locations** (building/rack → devices) and **Clients** (searchable inventory grid). Redaction applies to every page.

### 🏷️ Building and rack tags

UniFi does not expose floor or rack fields, so UniMapper uses UniFi device tags and a small, explicit convention: tag a device `building:HQ` (or `bldg:HQ`) and/or `rack:R12`. The generated **Locations** page nests real draw.io containers: a **Building** box holds its **Rack** boxes, each rack holds its device cards, and devices with no rack tag sit directly inside their building. A rack without a building tag becomes a standalone container. The exported containers use parent-relative geometry, so moving a building or rack in draw.io moves its contents with it, and the SVG preview paints the same nesting. The page is omitted when no visible device carries a location tag, so sites that do not use the convention see no extra clutter.

All shapes are native draw.io primitives, so files stay editable. Device artwork is optional and embedded into the file as data URIs (see below), so an exported `.drawio` remains self-contained. Wide client/device branches wrap into rows (1800 px by default), so a 40-client site stays a readable block instead of an 8,000 px strip.

### 💓 Client keepalive pings (optional)

Proxmox LXC containers that are running but idle can slip out of the UniFi client list. If you want UniMapper to gently remind the controller they are alive, enable the optional keepalive worker:

```env
CLIENT_PING_ENABLED=true
CLIENT_PING_INTERVAL=300   # seconds between cycles
CLIENT_PING_TIMEOUT=2      # seconds per echo request
CLIENT_PING_LIMIT=200      # maximum clients per cycle
```

It is **off by default**. Each cycle reads the controller (read-only) and sends a single ICMP echo request to each wired IPv4 client the controller currently marks offline; online clients, Wi-Fi clients, loopback, link-local and non-IPv4 addresses are skipped, and duplicate IPs are pinged once. Ping results are logged and summarised in `/api/status` under `keepalive`; nothing is written back to the controller. The app uses the OS `ping` tool, which the Docker image installs (`iputils-ping`).

## 🎨 Device artwork (icon pack)

UniMapper does not bundle vendor logos or product renders. If you have artwork you are licensed to use, drop it into `ICONS_DIR` and UniMapper embeds it into both the `.drawio` export and the SVG preview. Nothing is uploaded; files are read from disk and encoded locally.

Supported formats are **SVG, PNG, WebP, JPG and JPEG** up to `ICON_MAX_KB` (2 MB by default). When several files share a name, SVG wins over PNG, then WebP, then JPEG. Match names are case-insensitive and ignore punctuation and spaces, so `U6-LR.svg`, `u6lr.png` and `U6 LR.svg` all resolve to the same model.

For each device UniMapper tries, in order:

1. the **model code** (`U6LR`, `USW24POE`, `UDMPRO`),
2. the **model name** (`UniFi6LongRange`, `UniFiSwitch24PoE`),
3. the **device name / product name** (`U6Pro`, `US-16-150W`, `UAP-AC-PRO`),
4. the device **kind** (`gateway`, `switch`, `ap`, `pdu`, `nvr`, `other`),
5. an explicit **family** label when the controller provides one.

UniFi reports internal model codes for some hardware (for example `UAP6MP` is the U6 Pro and `U7PG2` is the UAP-AC-Pro); UniMapper maps the common ones to their product names so product-named artwork still matches. Renaming a device in UniFi also lets you target an icon by that name.

So `switch.svg` acts as a fallback for every switch, while `USW24POE.svg` overrides it for that model. Clients are always drawn as compact cards and ignore artwork.

```env
ICONS_DIR=C:\UniMapper\icons
ICON_MAX_KB=2048
```

Files that are too large or unreadable are skipped with a warning in the log; the card falls back to the drawn panel. Icons appear in a band between the device label and the port strip, so cards grow only when artwork is present; AP artwork replaces the status LED, and NVR artwork replaces the decorative drive bays.

**Licensing:** the icon pack is entirely operator-supplied. UniMapper ships no Ubiquiti artwork and does not download any. Vendor product images are generally trademarks; make sure your pack comes from a source that permits your use (your own photography, an official partner/media kit, or artwork you created). The `ICONS_DIR` folder is mounted at `/data/icons` in Docker Compose and is never committed to git.

## 🛡️ Security

UniMapper is designed as a **local-first** tool. It can read network inventory and, in `local` mode, holds a controller session.

- Binds to `127.0.0.1` by default; Docker ports are loopback-only.
- The embedded editor is **off** by default; the safe path is a local `.drawio` download or the server-rendered SVG. Enabling `https://embed.diagrams.net` sends topology to a third party.
- The client keepalive worker is **off** by default. When enabled it only pings wired clients the controller reports offline and never writes to the controller; ping commands use addresses already in the snapshot, not operator input.
- TLS verification is on by default. `ALLOW_INSECURE_TLS=true` is an explicit opt-in for self-signed UniFi console certificates.
- Credentials live in environment variables or `.env` (ignored by git and Docker build context); they are never written to the repository.
- Controller sessions are encrypted at rest with Fernet in SQLite. Use a high-entropy `SECRET_KEY` or protect `DATA_DIR/secret.key`.
- Sign-in endpoints are rate-limited per client (8 failures / 5 minutes), for both UniMapper and the controller login.
- Local account passwords are PBKDF2-SHA256 (600,000 iterations); session tokens are stored only as SHA-256 hashes.
- Mutations require a per-session CSRF token; cookies are `HttpOnly` and `SameSite=Lax`, and gain `Secure` on HTTPS.
- Roles are enforced on the server, not just hidden in the UI: viewers cannot save or delete. The guest demo is harder-scoped still: every readable API route is pinned to the built-in demo controller, and every controller login, account and editor mutation returns `403`.
- Read-only share links are bearer tokens: treat the URL as a secret, set the shortest useful expiry, and revoke links when a project ends. Redaction is on by default for a reason. The public page sets `noindex`, `no-store` and the same strict CSP as the app.
- Handover packs and reports contain network and client information. Store and send them with the same care as a controller export.
- Responses include a strict CSP, `nosniff`, `frame-ancestors 'self'`, no-referrer and a minimal permissions policy.
- API responses are `Cache-Control: no-store`.
- The UniFi controller cookie is stored server-side, encrypted; the app session cookie holds only a random token.

Before exposing it beyond your machine: terminate HTTPS, keep `DATA_DIR` owner-only, complete first-run setup, and do not run in `demo` mode as a public service. See [SECURITY.md](SECURITY.md) for the threat model and reporting process.

## 🔢 Versioning

UniMapper follows [Semantic Versioning](https://semver.org/) and [Keep a Changelog](https://keepachangelog.com/). The source of truth is `app/__init__.py`; it feeds the FastAPI metadata, `/api/health`, the UI badge and the draw.io `agent` attribute.

- Release notes: [CHANGELOG.md](CHANGELOG.md)
- Tag releases on `main` (`vMAJOR.MINOR.PATCH`).
- Add a changelog entry before tagging; never rewrite a published tag.
- CI runs the unit tests, `compileall`, a JavaScript syntax check and a Docker build on every push and pull request.

## ⚖️ License

UniMapper is **source-available**, not open source. The full terms are in [LICENSE](LICENSE).

- **Free for individuals:** you may use, copy and modify the software for personal, non-commercial purposes.
- **Commercial use requires permission:** resale, commercial use, sublicensing, paid hosting, or distribution as part of a commercial product is prohibited without prior written permission from the copyright holder.
- The software is provided **"AS IS"**, without warranty of any kind.
- The copyright notice is shown in [NOTICE](NOTICE). No rights to the project name or any vendor trademarks are granted.

## 🗂️ Project layout

```
app/
  main.py            FastAPI routes, snapshot cache, auth endpoints
  config.py          environment settings
  store.py           SQLite: encrypted sessions, local accounts, versions
  auth.py            password hashing, app sessions, roles
  versions.py        topology fingerprint, filter scope, XML validation
  facts.py           compact topology facts + "what changed" diff
  redact.py          masking for read-only share links
  shares.py          signed share tokens and expiry state
  preflight.py       connection checklist for the UI
  handover.py        in-memory zip handover pack
  models.py          Device/Port/Client/Graph types
  collect.py         raw UniFi payload normalisation
  report.py          support handover report (HTML, Markdown, JSON data)
  controllers/       demo, local (legacy + TOTP), apikey (integration), registry
  graph.py           topology build + filters + focus
  layout.py          layered layout, crossing minimisation, row wrapping
  drawio.py          .drawio XML emitter (port panels, anchors, styles)
  preview.py         server-rendered SVG preview
  icons.py           optional operator icon pack (model/family matching, data URIs)
  legend.py          link/port legend shared by draw.io and SVG
  topology.py        device/port inventory for the filter picker
  panels.py          shared panel geometry
  templates/         UI shell
  static/            CSS, theme bootstrap, embed handshake JS
docs/
  screenshots/       example screenshots used in this README
tests/
```

## 🧰 API

| Endpoint | Purpose |
|---|---|
| `GET /` | UI |
| `GET /api/session` | app login state, current user, CSRF token |
| `POST /api/setup` | create the first administrator (users table must be empty) |
| `POST /api/login` | app sign-in `{username,password}`; `guest`/`guest` opens the read-only demo |
| `POST /api/logout` | end the app session |
| `GET /api/users` | list local accounts (admin) |
| `POST /api/users` | create an account (admin) |
| `POST /api/users/{id}/password` | reset a password (admin) |
| `DELETE /api/users/{id}` | delete an account (admin) |
| `GET /api/versions` | saved versions for the current site + scope, with badges |
| `POST /api/versions` | save a version (editor/admin) |
| `GET /api/versions/{id}` | version metadata + XML |
| `GET /api/versions/{id}.drawio` | download a version |
| `GET /api/versions/{id}/diff` | what changed since a save (or `?against=<id>`) |
| `DELETE /api/versions/{id}` | delete a version (editor/admin) |
| `GET /api/preflight` | connection checklist for `controller` + `site` |
| `GET /api/handover.zip` | diagram + SVG + report + CSV handover pack |
| `GET /api/shares` | shared links for the current controller + site |
| `POST /api/shares` | create a redacted, expiring read-only link (editor/admin) |
| `DELETE /api/shares/{id}` | revoke a shared link (editor/admin) |
| `GET /share/{token}` | public read-only page |
| `GET /share/{token}.drawio` | public diagram download |
| `GET /share/{token}/diagram.svg` | public SVG preview |
| `GET /share/{token}/report.html` | public branded report page |
| `GET /share/{token}/report.md` | public Markdown report |
| `GET /api/status` | mode, auth state, site, controller, current user |
| `GET /api/controllers` | configured controllers (never includes secrets) |
| `GET /api/sites` | sites visible to the selected controller |
| `GET /api/topology` | devices, ports and per-port client counts for the filter picker |
| `POST /api/auth/login` | controller `{username,password}` → `ok` or `totp_required` |
| `POST /api/auth/totp` | `{code}` to finish a 2FA controller login |
| `GET /api/diagram` | `{xml, stats, warnings, revision}` for current filters |
| `GET /api/diagram.drawio` | download the XML |
| `GET /api/preview.svg` | server-rendered preview |
| `GET /api/report` | site report data: cover, health score, recommendations, charts, summary, networks, Wi-Fi, firewall, inventory |
| `GET /api/report.html` | standalone printable report download |
| `GET /api/report.md` | Markdown report download |
| `GET /api/health` | liveness |

Diagram query parameters: `controller`, `site`, `clients=all|wired|none`, `labels=ports|speeds|none`, `ports_on_devices`, `hide_offline`, `unmanaged`, `max_clients`, `vlan`, `focus`, `exclude_devices`, `hide_ports`, `collapse_ports`, `legend`, `redact=1`, `refresh`, `theme=light|dark` (preview only). Reports and the handover pack accept `redact=1` too, so a screenshot, PDF or zip can be produced without exposing addresses, MACs or client names.

`GET /api/diagram`, `GET /api/diagram.drawio`, saved versions, share downloads and the handover pack return a multi-page `mxfile`: **Topology**, then **VLANs**, one **VLAN n** page per busy VLAN (up to 12), **Wi-Fi**, **Locations** and **Clients** when that data exists. The SVG preview stays a single topology page.

## 🧪 Tests

```powershell
python -m unittest discover -s tests -v
```

The core pipeline (normalisation, graph/filters/focus, layout, XML and SVG) is dependency-free and covered by these tests, including extra diagram pages, client aggregation, drift diffing, redaction, share tokens, handover packs, branding and preflight assessment.

## ⚠️ Known limitations / next steps

- The legacy API is undocumented and can change between releases; keep the adapter isolated.
- Controller clients are created lazily and the `controllers.json` file is read at startup; restart after editing it.
- One physical topology page plus VLAN overview, per-VLAN, Wi-Fi, location and client pages. Per-VLAN pages cover the 12 busiest VLANs, and a page lists at most 24 clients individually before summarising the rest on the Clients page. Rack containers on the topology canvas are next; location tags currently drive the Locations page.
- Layout is ranked and crossing-minimised but is not a full ELK port: very wide layers wrap into rows, and a node with links to both ends of a layer can still leave a few crossings.
- Diagram edits are saved as **versions** in SQLite when you use **Save current diagram** or **Upload edited .drawio**. Edits that are only in the browser are still lost when the tab closes, so save before you leave.
- Icons are generic primitives unless you supply an operator icon pack. UniMapper bundles no Ubiquiti trademarks; without `ICONS_DIR` the diagram uses the drawn panels.
- Client limits keep large sites readable; overflow clients now aggregate by attachment port, and the Clients page lists all of them.
- Report completeness depends on firmware: Wi-Fi, firewall and health sections are empty when the controller does not expose those endpoints.
- CPU, memory, temperature, PoE budget and update state are model-dependent; a device that does not report a value shows `—` rather than an estimate. Firmware update availability is only shown when the controller exposes upgrade metadata for that device.
- The report health score is a deterministic heuristic over the automated support checks, not a guarantee of network security or performance. Use it to prioritise a manual review.

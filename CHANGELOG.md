# Changelog

All notable changes to UniMapper are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- Replaced the Apache-2.0 license with a source-available license that is
  free for personal, non-commercial use; commercial use, resale, sublicensing,
  paid hosting and distribution as part of a commercial product require prior
  written permission from the copyright holder (see `LICENSE`).

## [0.16.0] - 2026-12-17

### Added

- **Built-in guest demo.** The sign-in dialog now has **Open guest demo**,
  which signs in with `guest` / `guest` to a persisted, read-only viewer
  session over the sample dataset. Choose **Exit guest demo** from the account
  menu to return to the sign-in dialog and switch to a real account.
- Guest sessions are pinned to the built-in `Guest demo` controller and its two
  demo sites. They cannot see configured controllers, real sites, real saved
  versions or shared links, cannot sign in to a controller (including TOTP),
  and are refused every save, delete, share and account-management route.
- `guest` is reserved for the built-in account and `guest-demo` for the demo
  controller. The hidden session owner is excluded from setup checks, the
  account list, password resets and deletion, so first-run setup and existing
  local accounts behave as before.
- Account and saved/share controls in the UI reflect the guest demo's
  read-only scope, including disabled save and share actions.

## [0.15.1] - 2026-12-17

### Fixed

- **Report refresh links.** Refreshing the site report now puts `refresh=1`
  on the Download HTML and Download Markdown links too, so downloading after
  a refresh no longer falls back to the cached snapshot.
- **Focus matches aliases and hostnames.** A client labelled by its UniFi
  alias can still be focused by either its alias or the DHCP hostname the
  controller reports.

### Added

- FastAPI endpoint smoke tests covering status and keepalive state, the
  multi-page diagram with nested Locations containers, redacted diagram and
  report downloads, and report refresh parameters.

## [0.15.0] - 2026-12-17

### Added

- **Alias-first client labels.** A client's UniFi alias (the `name` shown in
  the UniFi client list) now wins over its DHCP hostname in the topology,
  VLAN/Wi-Fi/Locations/Client pages, reports and handover packs. The hostname
  is used only when no alias is set. This keeps labels useful when a
  controller keeps a stale DHCP hostname for a reused address.
- **Nested Locations containers.** The Locations page now emits real draw.io
  containers: buildings hold racks, racks hold device cards, and devices
  without a rack sit directly in their building. Racks without a building tag
  stand alone. Containers use parent-relative geometry, so moving a building
  or rack moves its contents, and the SVG preview paints the same nesting.
- **Optional client keepalive worker.** Off by default
  (`CLIENT_PING_ENABLED=false`). When enabled, it reads the controller and
  sends one echo request per cycle to wired IPv4 clients the controller marks
  offline (useful for idle Proxmox LXC containers), with interval, timeout and
  per-cycle limit settings. Nothing is written back to the controller. The
  Docker image installs `iputils-ping` and Compose passes the settings.
- `SNAPSHOT_TTL` is now passed through Docker Compose.

### Fixed

- draw.io edge labels now carry a perpendicular label offset, so Wi-Fi dBm,
  speed and other edge labels no longer sit on top of link lines in the
  exported/embedded diagram, matching the SVG preview's background plate.
- Redaction now covers client aliases as well as addresses, MACs and client
  hostnames in reports, exports, shares and handover packs.
- The duplicate-display-name warning is community-generic and explains that
  duplicates are separate MAC addresses (which may be real devices) and that
  the controller can also hold a stale DHCP hostname for a reused address.

## [0.14.0] - 2026-12-16

### Added

- **Per-VLAN pages.** The busiest VLANs now get their own native draw.io page,
  answering "what is on VLAN 20" without reading the summary matrix:
  - devices that carry the VLAN, labelled with access and trunk port counts;
  - SSIDs mapped to that VLAN, with security, band, guest and disabled state;
  - clients on the VLAN with IP and switch/port or AP/SSID/signal attachment;
  - a summary card when a VLAN has more than 24 clients, pointing at the
    complete Clients page.
- Up to 12 VLAN pages are emitted, selected by activity and then ordered by
  VLAN id, so a controller with dozens of VLANs does not turn a handover pack
  into a hundred tabs. Client, device, port and VLAN filters apply to these
  pages, and redaction covers their labels like every other page.

## [0.13.1] - 2026-12-16

### Fixed

- Edge labels in the SVG preview no longer sit on top of their link. Speed,
  port and Wi-Fi signal (`dBm`) labels now sit on a small background plate in
  the clear corridor above the horizontal run, or beside a straight vertical
  uplink, so the line no longer runs through the text. Works in both themes;
  the draw.io export already used a label background.

## [0.13.0] - 2026-12-16

### Changed

- **New layered topology layout.** The tidy tree is replaced by a ranked,
  crossing-minimised layout:
  - nodes are ranked by a breadth-first pass from the gateway, preserving the
    familiar top-down order;
  - each layer starts in port order, then barycentre sweeps and adjacent
    transposition pull related branches together and remove avoidable
    crossings;
  - parents are centred over their children, with alternating parent and child
    alignment so long chains stay straight;
  - wide fan-outs wrap into extra rows at the configured width limit instead of
    stretching the sheet sideways, and the origin is normalised so the sheet
    keeps a predictable margin.
- Redundant and wireless links now influence placement instead of being drawn
  over a tree that ignores them, so dual-homed devices sit near both parents.
- The same filters produce the same geometry on every request; the demo
  topology is now about 20% narrower at the same vertical detail with no
  adjacent-layer crossings.

### Added

- Layout tests now cover inversion counting, a synthetic cross-link topology
  with a bounded crossing count, and deterministic output.

## [0.12.1] - 2026-12-15

### Fixed

- draw.io now paints links behind device, client and LLDP-discovered cards, so
  a connector can no longer cross over a card in the exported or embedded
  diagram.
- **Generate diagram** now bypasses the 45-second snapshot cache, matching
  **Refresh inventory**, so a client or device removed in UniFi disappears on
  the next click.
- The official integration API lists known clients; an explicit offline or
  disconnected status is now honoured by **Hide offline** instead of marking
  every client online.

## [0.12.0] - 2026-12-15

### Added

- **Multi-page draw.io export.** The `.drawio` file now contains a **Topology**
  page plus derived pages built from the same snapshot and filters:
  - **VLANs** maps every VLAN to the devices that carry it, labelled with access
    and trunk port counts, network name, subnet and client count.
  - **Wi-Fi** maps SSIDs to the APs serving them, with security, band, VLAN and
    client counts, including SSIDs seen only in client data.
  - **Locations** groups devices by UniFi tags using the convention
    `building:<name>`/`bldg:<name>` and `rack:<name>`. A device can belong to a
    building and a rack; `/` works as well as `:`. The page is omitted when no
    device carries a location tag.
  - **Clients** is a full inventory grid with IP, MAC, VLAN, switch/AP, port,
    SSID, signal and online state. It ignores the topology page's max-clients
    limit, so nothing is missing from a handover pack.
  - Every page is native, editable draw.io and redaction applies to all pages.
  - The embedded editor, saved versions, share downloads and handover packs use
    the same multi-page document.

### Changed

- **Client overflow now aggregates instead of disappearing.** When the
  max-clients limit is reached, remaining clients collapse into one summary card
  per switch port (or per AP for Wi-Fi) with a count and VLANs. The warning names
  how many clients were grouped and points at the Clients page for the full list.
- Device scope (including downstream exclusions) is now shared between the
  topology and the extra pages, so hiding a device hides it everywhere.

### Fixed

- Page title cards no longer inherit a meaningless device tooltip.
- Wi-Fi and VLAN links always anchor on the left/right edges, so column pages
  route cleanly even when cards sit at different heights.
- The duplicate-hostname warning now tells operators that both clients may be
  real devices, and to verify them in their UniFi console and remove any stale
  client record, instead of assuming a stale record.

## [0.11.0] - 2026-12-14

### Added

- **Connection preflight.** **Test connection** runs a checklist for the selected
  controller: auth mode, session or API key, HTTP/TLS transport, visible sites,
  inventory counts, artwork and the next step. Failures include the exact remedy,
  including the UniFi OS 4.x requirement for local API keys.
- **Live / NOC mode.** Refresh the diagram every 30 seconds, 1 minute or 5
  minutes. The header shows the last and next update, pauses while the tab is
  hidden, and highlights devices that appeared, went offline, came back or
  disappeared since the previous tick. The setting is remembered per browser.
- **One-click handover pack.** A zip with the draw.io diagram, SVG preview,
  branded report (HTML and Markdown), Excel-friendly device/client/network/Wi-Fi
  CSVs, a metadata JSON file and a contents README.
- **Shareable read-only links.** Create expiring, revocable `/share/<token>`
  links with a public page, diagram download and optional report. IP addresses,
  MAC addresses and client hostnames are redacted by default, with stable
  placeholders that keep topology references readable.
- **Version drift / "what changed".** Each save now records a compact fact
  sheet. **Compare** shows devices, clients, networks, SSIDs and health changes
  against the current topology or between two saves.
- **Redaction for every export.** A **Redact IPs, MACs and client names**
  toggle masks the live diagram, the on-screen report, SVG/PNG previews, the
  `.drawio` download and the handover pack. Placeholders are stable within the
  view, so ports and uplinks stay readable for screenshots and client demos.
- **Report branding.** `REPORT_COMPANY`, `REPORT_PREPARED_BY` and `REPORT_LOGO`
  add a company line, preparer and self-contained logo to report covers,
  footers, handover packs and shared reports.

### Fixed

- Icon matching now falls back to the device name, so product-named artwork
  (for example `US-16-150W.png`, `U6-Pro.png`) resolves even when the
  controller reports an internal model code.
- Corrected the model catalog: `U7PG2` is the UAP-AC-Pro (not a Wi-Fi 7
  model), and `UAP6MP` (U6 Pro) and `US16P150` (US-16-150W) are now mapped.
- Clients that reuse a hostname are now labelled with a short IP/MAC suffix
  and raise a warning, so a stale controller record cannot look like a
  duplicated device on the diagram.
- The report HTML now uses the response CSP nonce for its inline styles, so it
  can also be rendered in-page by the public share view.

### Changed

- `apikey` mode now explains that local Network API keys require UniFi OS 4.x
  with UniFi Network 9.0.114 or newer. The README and `.env.example` also
  distinguish local keys from Site Manager cloud keys, which do not authenticate
  against a local console.
- Report covers and handover packs use the configured branding when present;
  otherwise they keep the previous UniMapper-only presentation.

## [0.10.0] - 2026-12-12

### Added

- **Multiple controllers and sites.** A `controllers.json` in `DATA_DIR` defines
  any number of controllers, each with its own auth mode, credentials and site
  allow-list. The sidebar has a controller picker and a site picker, and the
  diagram, WAN panel, report, device filters and saved versions all follow the
  selection. `controllers.example.json` documents the file; the single
  `CONTROLLER_URL` setup keeps working unchanged.
- A **WAN health** panel in the sidebar shows the controller's WAN status, ISP,
  public address, latency, throughput and uptime. It merges the `www` and `wan`
  health items into one record and hides rows the controller did not report.
- The diagram's **Internet** node now carries the WAN address and latency, and
  its cloud is tinted by the WAN health state (green, amber or red).
- Apache-2.0 license, `NOTICE` and `pyproject.toml` project metadata.
- GitHub Actions CI: unit tests, `compileall`, JavaScript syntax check and a
  Docker build on every push and pull request.
- Weekly Dependabot updates for pip, GitHub Actions and the Docker base image.

### Fixed

- Gateway cards now prefer the controller's LAN/management address (`lan_ip` /
  `lanIp`) instead of the WAN address, so a UDM no longer shows its public
  `100.x` address next to the Internet node that already reports it.
- Printing the in-app site report now forces dark text and light table rules, so
  a dark-themed session no longer prints pale text on white paper.
- Wireless signal strengths are normalised to negative dBm, so controllers that
  report the magnitude (for example `51`) no longer produce labels that mix
  `51 dBm` with `-53 dBm`.
- 2FA codes are normalised to ASCII digits, so authenticator displays such as
  `123 456` or `123-456` are accepted instead of being sent with separators. The
  controller sign-in field now shows the expected 6-digit format.

### Changed

- Saved diagram versions are scoped by controller as well as site. Existing
  versions are assigned to the default controller on first start, so they stay
  visible after upgrading.
- `SECURITY.md` now lists the 0.10.x line as the supported version.

## [0.9.0] - 2026-12-10

### Added

- **Switch port profiles and VLANs**: legacy `port_table` ports now carry the
  native network and tagged VLANs (`tagged_networkconf_ids`), plus the resolved
  port-profile name from `/rest/portconf`. The integration adapter maps the
  equivalent `taggedVlans`/`portProfile` fields. Trunks show a blue cap; access
  ports show a VLAN colour band.
- **LAG and STP state**: aggregated ports are detected from `lags`,
  `op_mode=aggregate`/`aggregate_members`, or `aggregated_by`; LAG members carry
  a teal band, LAG uplinks draw thicker and teal, and the edge label includes
  the LAG name. `stp_state` is normalised from numeric codes, STP-blocked ports
  get a red outline, and STP-blocked uplinks are dashed red.
- **Disabled ports** are dashed and greyed in both draw.io and the SVG preview.
- The filter picker annotates ports with trunk, LAG, STP-blocked, disabled and
  access-VLAN state, and the summary panel reports VLAN, trunk, LAG, blocked and
  disabled counts.
- The legend gains **LAG**, **Trunk**, **Access VLAN**, **STP blocked** and
  **Disabled** entries; the report device inventory's Ports column summarises
  the same roles.
- Demo data now exercises a two-port LAG between the gateway and core switch,
  trunk uplinks, an STP-blocked port and a disabled port.

### Fixed

- The report Ports column counts port errors explicitly instead of relying on a
  stale local.

## [0.8.0] - 2026-12-10

### Added

- **Per-device and per-port filtering**: the sidebar lists every controller
  device with its attached wired clients. Untick a device to hide it and its
  downstream subtree, or set a busy port to **Show**, **Collapse** or **Hide**.
  Collapsing replaces all clients on that port with one card showing the count,
  VLANs and a tooltip sample, so VM/LXC hosts no longer flood the canvas.
- `GET /api/topology` exposes the device/port inventory (including client
  counts and sample hostnames) for the picker; it respects `vlan` and
  `hide_offline`.
- **Diagram legend**: an optional theme-aware key for copper/fiber/wireless/
  LLDP/client links and switch port states, rendered in both `.drawio` and the
  SVG preview. Toggle it with **Show legend on the diagram**.
- **Live summary panel**: devices, clients, links, unmanaged neighbours, device
  mix by family, wired/Wi-Fi split and collapsed/hidden counts.
- New diagram selectors `exclude_devices`, `hide_ports` and `collapse_ports`.
  They participate in saved-version scopes and labels; legacy scopes keep their
  hashes because the new fields are only included when used.

## [0.7.0] - 2026-12-10

### Added

- **Operator icon pack**: point `ICONS_DIR` at a folder of SVG, PNG, WebP or
  JPEG artwork and UniMapper embeds it into the `.drawio` export and the SVG
  preview as data URIs. Matching uses the model code, then model name, then
  device kind/family, so a single `switch.svg` can stand in for a whole class
  while `USW24POE.svg` overrides it for one model.
- `ICON_MAX_KB` (default 2048) caps the size of embedded files; oversized or
  unreadable icons are skipped with a log warning and the drawn panel remains.
- Device cards grow only when artwork is present. AP artwork replaces the status
  LED and NVR artwork replaces the decorative drive bays, keeping the port strip
  and labels intact.
- `/api/status` reports how many icons are loaded.
- Docker Compose mounts `/data/icons` and documents both icon variables; no
  vendor artwork is bundled, so operators must supply their own licensed pack.

## [0.6.0] - 2026-12-09

### Added

- **Report 2.0 — client-ready handover document**: a cover page with site,
  generation time, controller/mode and confidentiality note; a 0–100 health
  score with grade and executive summary; and a contents bar linking every
  section in the app.
- **Fleet health charts**: device online state, wired/Wi-Fi client mix, firmware
  status and per-switch PoE draw against budget, rendered as theme-aware SVG and
  CSS charts that also print.
- **Prioritised recommendations** group support findings into high, medium and
  low priority with affected item names, ordered by severity and frequency.
- Standalone HTML and printable reports use a dedicated cover page, repeating
  table headers, print-sized charts and page-break rules; Markdown now includes
  the assessment, executive summary and recommendations.
- `GET /api/report` now returns `cover`, `score`, `executive_summary`, `charts`,
  `recommendations` and `toc` alongside the existing sections.

## [0.5.0] - 2026-12-09

### Added

- **Device health and firmware visibility**: CPU, memory, temperature, PoE draw
  and budget, port error/drop counters, uptime and firmware-update state are
  collected from `stat/device` and shown in the site report.
- The device inventory table gains **Load**, **Temp**, **Errors** and
  firmware-update columns, and PoE now shows draw against budget.
- **Support checks** flag available firmware updates, high temperatures and PoE
  budgets at 90% or more. Health and WAN also shows upload/download throughput.
- draw.io device tooltips show load, temperature, PoE and update state without
  changing the diagram layout.
- Integration-API devices now carry uptime, CPU/memory, temperature and
  firmware fields when the payload provides them.

## [0.4.0] - 2026-12-08

### Added

- **Site report** for support handovers, available to every signed-in role. It
  summarises health/WAN, networks and VLANs (with DHCP, DNS and domain), Wi-Fi
  SSIDs, firewall rules and zone policies, device firmware/uplink/PoE and client
  placement. A short **Support checks** section flags offline devices, open or
  WEP Wi-Fi, incomplete DHCP ranges and disabled firewall rules.
- Print/PDF styling, a standalone HTML download and a Markdown download, plus the
  `/api/report`, `/api/report.html` and `/api/report.md` endpoints.
- Legacy collection now reads `wlanconf`, `firewallrule`, `firewallgroup`,
  `firewallzone`, `firewallpolicy` and `stat/health` on a best-effort basis.
  Integration-API snapshots fill in Wi-Fi and firewall data where available.

## [0.3.1] - 2026-12-08

### Added

- **Port numbers on device and client cards**: each device shows its uplink
  port beside its IP, and wired clients show the switch port they use, so large
  scans keep clear connection lines. Enable or disable it with **Put port
  numbers on device cards**, the `ports_on_devices` query parameter, or the
  saved-version scope. Enabled by default.

### Changed

- With ports on cards, edge labels show speed and PoE without repeating the
  port. Turning the option off restores the previous edge-label layout.

## [0.3.0] - 2026-12-07

### Added

- **Local accounts, independent of the UniFi controller**: first-run setup
  creates the initial administrator, and an admin can add `admin`, `editor`
  and `viewer` accounts with per-account password resets.
- **Saved diagram versions** stored in SQLite with the edited draw.io XML, the
  filter scope, the author and a topology fingerprint. Each row is marked
  **Latest**, **Up to date** or **Topology changed**, and can be loaded into the
  editor, downloaded or deleted.
- Save the current diagram, or upload an edited `.drawio` file when the
  embedded editor is disabled.
- `/api/session`, `/api/setup`, `/api/login`, `/api/logout`, `/api/users` and
  `/api/versions` endpoints, plus `APP_AUTH`, `SESSION_HOURS`,
  `SESSION_MAX_DAYS`, `COOKIE_SECURE`, `VERSION_RETENTION` and `MAX_VERSION_MB`.
- Port-accurate uplinks: switch and gateway edges now anchor on the parent
  device's real port using `uplink_remote_port`, with the parent LLDP table as a
  fallback. The SVG preview uses the same anchors.

### Security

- PBKDF2-HMAC-SHA256 password hashing (600,000 iterations, 12-character
  minimum), hashed session tokens, per-session CSRF tokens and server-side role
  checks.
- Login throttling for app accounts as well as the controller, and guard rails
  against deleting the last administrator or your own account.
- Uploaded versions are size-limited and reject DTDs, entities and non-draw.io
  roots.

## [0.2.1] - 2026-12-07

### Changed

- Pin the bundled draw.io container to `jgraph/drawio:32.8.0` by digest
  instead of the floating `latest` tag, for reproducible, reviewable deploys.
- Emit draw.io documents with `DRAWIO_VERSION=32.8.0` so the file metadata
  matches the editor the Compose stack ships.

## [0.2.0] - 2026-12-06

### Added

- Light/dark theme with an accessible toggle, OS preference detection and
  `localStorage` persistence. The theme applies before first paint and follows
  into the embedded draw.io editor and the SVG fallback.
- API-key mode now tries the private Network API first, so a key that is
  accepted there yields port tables, uplinks, LLDP and PoE without a password.
  It still falls back to the official integration API.
- Security headers middleware (CSP with per-request nonce, `nosniff`,
  `frame-ancestors`, referrer and permissions policies).
- Per-client rate limiting for local sign-in and TOTP endpoints.
- `SECURITY.md` with the threat model and reporting process.
- Changelog and documented release/versioning workflow.
- Layout wraps wide branches into rows (default 1800 px) instead of producing
  multi-thousand-pixel canvases on large sites.

### Changed

- Default bind address is `127.0.0.1` instead of `0.0.0.0`.
- The embedded editor is off by default (download + SVG preview); Docker
  Compose enables the bundled local draw.io container. The cloud editor is an
  explicit opt-in because it sends topology to diagrams.net.
- TLS verification is enabled by default; `ALLOW_INSECURE_TLS` is now an
  explicit opt-in.
- Docker Compose ports bind to loopback by default.
- Session-store passphrases are stretched with PBKDF2-HMAC-SHA256 (600k
  iterations) instead of a single SHA-256 hash.
- Session database and generated key files are owner-only where the OS allows.
- The UI now shows the running version, and draw.io metadata uses the same
  version string.

### Fixed

- Preview WAN link anchors to the gateway WAN port block.
- Preview labels use theme-aware colors and per-kind placement.

## [0.1.0] - 2026-12-06

### Added

- Initial runnable scaffold: demo/local/API-key controllers, normalized UniFi
  snapshot, filters, deterministic layout, native `.drawio` emitter, SVG
  preview, draw.io embed handshake, Docker packaging and tests.

Add compare/release links here once the public repository URL is known.

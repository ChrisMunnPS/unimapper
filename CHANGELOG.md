# Changelog

All notable changes to UniMapper are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

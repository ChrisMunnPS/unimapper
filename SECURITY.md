# Security

## Supported versions

Security fixes land on the latest release line. Until the project has a public
release cadence, treat `main` and the newest tag as supported.

| Version | Supported |
|---|---|
| 0.2.x | Yes |
| 0.1.x | No |

## Reporting a vulnerability

Do not open a public issue for a vulnerability or for anything containing
controller credentials, API keys, session cookies or customer topology data.

Send a private report with:

- affected version or commit,
- a short description and impact,
- reproduction steps or a proof of concept,
- whether the issue is already public.

If a secret was exposed, rotate it first: revoke the UniFi API key, change the
local account password, and replace `SECRET_KEY` plus `DATA_DIR/secret.key`.
Rotating the session key invalidates stored controller sessions.

## Threat model

UniMapper is a local-first service. It reads network inventory and, in `local`
mode, can hold a UniFi controller session. It is **not** a multi-tenant service
and has no user accounts of its own.

In scope:

- Leakage of controller credentials, API keys or session cookies at rest or in
  responses/logs.
- Authentication bypass or brute-force on the local login/TOTP endpoints.
- Cross-site scripting, clickjacking or cross-origin data access in the UI.
- SSRF or unsafe redirects caused by controller responses.
- Supply-chain and dependency issues.

Out of scope:

- An attacker who already has local access to the machine, `DATA_DIR` or the
  process environment.
- Denial of service by someone who can reach the port directly.
- The security of draw.io (cloud or self-hosted) or of the UniFi controller
  itself.
- Topology data intentionally exported to `.drawio` or PNG files.

## Security controls

- **Bind address**: `127.0.0.1` by default; Docker publishes loopback-only.
- **TLS**: verification enabled by default. Self-signed console certificates
  require `ALLOW_INSECURE_TLS=true`, which is documented as a deliberate
  trade-off.
- **Secrets**: environment or ignored `.env`; never returned by the API and not
  copied into the Docker build context.
- **Session storage**: Fernet-encrypted SQLite. Passphrases are stretched with
  PBKDF2-HMAC-SHA256 (600,000 iterations). Owner-only file modes are applied
  best-effort.
- **Login throttling**: eight failures per client per five minutes for local
  sign-in and TOTP.
- **Headers**: CSP with a per-response nonce, `X-Content-Type-Options`,
  `X-Frame-Options`/`frame-ancestors`, `Referrer-Policy`, `Permissions-Policy`
  and HSTS over HTTPS.
- **Caching**: API responses use `Cache-Control: no-store`.
- **Input validation**: FastAPI/Pydantic query and body validation; diagram
  filters are bounded.

## Deployment checklist

1. Keep `HOST=127.0.0.1` unless you have a reason to expose it.
2. Put HTTPS and authentication in front of any shared deployment.
3. Generate a high-entropy `SECRET_KEY` and keep it outside the repository.
4. Restrict `DATA_DIR` to the service account.
5. Use a dedicated read-only UniFi account or a scoped API key.
6. Do not run public instances in `demo` mode; it is an unauthenticated service.
7. Export and review `pip` dependencies before a release; pin versions in your
   deployment image.
8. Back up only what you need; the session database contains controller cookies.

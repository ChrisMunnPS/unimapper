# Security

## Supported versions

Security fixes land on the latest release line. Until the project has a public
release cadence, treat `main` and the newest tag as supported.

| Version | Supported |
|---|---|
| 0.10.x | Yes |
| 0.4.x - 0.9.x | No |
| 0.1.x - 0.3.x | No |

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
mode, can hold a UniFi controller session. It has its own local accounts and a
small saved-version store, but it is **not** a multi-tenant service and has no
remote identity provider.

In scope:

- Leakage of controller credentials, API keys, app passwords, session tokens or
  saved topology XML at rest or in responses/logs.
- Authentication bypass, privilege escalation between roles, CSRF, or
  brute-force on either the app or controller login endpoints.
- Cross-site scripting, clickjacking or cross-origin data access in the UI.
- SSRF or unsafe redirects caused by controller responses.
- Malicious `.drawio` uploads (XXE, entity expansion, oversized payloads).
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
- **App accounts**: passwords use PBKDF2-HMAC-SHA256 (600,000 iterations, random
  salt) with a 12-character minimum. Unknown usernames still pay the hashing
  time, and comparisons are constant-time.
- **App sessions**: 32-byte random tokens stored only as SHA-256 hashes, with
  idle and absolute expiry, server-side revocation, an `HttpOnly`/`SameSite=Lax`
  cookie and a per-session CSRF token required for every mutation.
- **Authorization**: `admin`, `editor` and `viewer` are enforced on the server.
  First-run setup is only permitted while the users table is empty; the last
  administrator and the acting account itself cannot be deleted.
- **Version uploads**: `MAX_VERSION_MB` cap, DTD/entity declarations rejected,
  root element restricted to `mxfile`/`mxGraphModel`, names and notes sanitised.
- **Login throttling**: eight failures per client per five minutes for app
  sign-in, controller sign-in and TOTP.
- **Headers**: CSP with a per-response nonce, `X-Content-Type-Options`,
  `X-Frame-Options`/`frame-ancestors`, `Referrer-Policy`, `Permissions-Policy`
  and HSTS over HTTPS.
- **Caching**: API responses use `Cache-Control: no-store`.
- **Input validation**: FastAPI/Pydantic query and body validation; diagram
  filters are bounded.

## Deployment checklist

1. Keep `HOST=127.0.0.1` unless you have a reason to expose it.
2. Complete first-run setup and keep `APP_AUTH=local` for any shared deployment.
3. Put HTTPS in front of any shared deployment so cookies gain `Secure` and
   credentials are not sent in clear text.
4. Generate a high-entropy `SECRET_KEY` and keep it outside the repository.
5. Restrict `DATA_DIR` to the service account; it holds account hashes, session
   hashes, encrypted controller sessions and saved topology.
6. Use a dedicated read-only UniFi account or a scoped API key.
7. Do not run public instances in `demo` mode; it is an unauthenticated service.
8. Export and review `pip` dependencies before a release; pin versions in your
   deployment image.
9. Back up only what you need; the database contains controller cookies and
   topology. Rotating `SECRET_KEY` invalidates stored controller sessions.

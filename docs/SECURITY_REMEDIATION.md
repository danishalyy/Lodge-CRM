# Security checklist remediation — 25 November 2026

This release addresses the five application findings in [the original review](SECURITY_CHECKLIST_REVIEW.md). It preserves the existing account, tenant, role, department, assignment, subscription, CSRF, MFA and audit controls. No live Hostinger installation or customer data was changed.

## Changes

| Finding | Remediation |
|---|---|
| Next.js advisories | Pin Next.js and its lockfile to 15.5.29. Disable unused framework image optimisation. Recheck dependencies and production build. |
| Upload safety | Sign the exact content length, actual SHA-256 checksum and create-only `If-None-Match` header; validate real formats in a bounded subprocess; promote accepted bytes to a server-only verified key; serve that key instead of replaceable staging. |
| Abuse controls | Aggregate IP and subject login budgets, coarse IP/API-session budgets, bounded request bodies/deadlines, distributed SSE leases, media upload budgets and a global media-verification lease. |
| Browser policy | Fresh server-generated nonces on dynamic HTML/Next bootstrap/theme scripts; no inline-script/eval permission in production; exact configured media connection origin; self-only workers; static offline script. |
| Guard coverage | Discover all router sources/aliases and constant-based routes; fail on unresolved paths. A regression compares the static inventory with all 205 registered operations. |

## Updating an installation

Keep the existing ignored environment file, database/media volumes and encryption keys. Do not regenerate credentials/keys, run `down -v`, or restore over customer data. Back up and rehearse on staging first, using [production operations](PRODUCTION_OPERATIONS.md).

Development installations continue to use the existing Compose command from the repository root:

```sh
docker compose --env-file infra/.env -f infra/docker-compose.yml up -d --build
```

Production must also use `infra/compose.production.yml`, as documented in the operations runbook. The web service now receives `MEDIA_PUBLIC_ORIGIN` from `OBJECT_STORAGE_PUBLIC_ENDPOINT`; the production overlay uses the configured HTTPS media domain. Custom non-Compose deployments must set `APP_ENV=production` and `MEDIA_PUBLIC_ORIGIN=https://your-exact-media-origin` for the web runtime. Multiple intended media origins may be comma-separated; wildcards, credentials and arbitrary HTTPS origins are not granted. Changing this runtime setting requires restarting web, not publishing a client secret.

Set API `FORWARDED_ALLOW_IPS` to the **actual private proxy IPs or Compose-network CIDR**, determined on the host (for example, inspect the actual network using `docker network inspect YOUR_COMPOSE_NETWORK`). Do not copy an example subnet blindly. Caddy overwrites the forwarded client-IP header; Uvicorn trusts only the explicit configured proxy list. A wildcard/public trust range fails production preflight. The default loopback setting is conservative but a container proxy can then appear as one shared IP and exhaust aggregate budgets; verify real client-IP handling before launch. No browser-provided forwarding header is read directly by the application.

No database schema migration is needed for these fixes. Existing metadata/records remain. Existing media is verified lazily before new download links are issued; malformed legacy files are refused rather than served. Keep a protected backup of original media and review rejected legacy files with the owner.

## Upload protocol and storage

Browser code already passes the server's `required_headers` to PUT. The updated response includes `x-amz-checksum-sha256` and `If-None-Match: *`. The browser supplies the signed Content-Length automatically from the File/Blob. Do not hardcode, remove or persist old upload headers/URLs. A PUT capability expires after 15 minutes, can create only its staging key, and cannot overwrite it. The checksum is enforced by storage, not just stored as user-provided metadata.

The S3-compatible service and CORS policy must support signed length, SHA-256 checksums, conditional PUT and the returned headers. MinIO was exercised directly in an isolated test, including browser-style preflight. Other storage providers require their own contract rehearsal. Unsupported conditions/checksums fail closed; do not remove these requirements to make an incompatible provider accept uploads.

Photos supported by the existing app (JPEG, PNG, WebP, HEIC/HEIF) are decoded, not accepted merely by extension/MIME. Only still images up to 32 million pixels and 25,000,000 bytes are accepted. Passive PDF attachments are parsed with bounds; JavaScript/automatic actions, embedded files, active content and encrypted/over-complex documents are refused. Parser CPU, address space and wall time are bounded in a subprocess. This is format/active-content validation, not a claim of comprehensive antivirus detection. Original image bytes/metadata are preserved; establish the intended photo/EXIF/privacy policy for recipients.

Registration checks the actual size/digest and creates a separate verified object using a server-only, create-only write. Issued download links reference only the verified object. Its identity, type, size and trusted verification metadata are checked before signing. Replacing a staging object, including using an old capability, does not replace the registered download. Attachment registration retries are idempotent only when owner and all details match. Storage/configuration failure returns a bounded error, not an unsafe fallback.

Object backups now preserve bounded S3 user metadata, including verified-file provenance, alongside content type. Restore validates that metadata before writing; older archives without it remain supported. Unit and isolated MinIO round trips confirm restored verified files remain downloadable. Use the updated backup and recovery code together.

Keep worker and beat running. Every five minutes, a bounded job scans up to 100 object summaries and removes server-issued staging keys older than two hours **only when no media/attachment record references the key**. It uses the same advisory lock as registration, rechecks DB references under the trusted worker RLS context, and removes a matching orphan verified derivative where present. Registered objects, fresh uploads, unrelated paths and legacy/manual filenames are retained. Registered source plus verified copies can require about twice the original storage; size the encrypted disk/backups and configure host/storage quotas and free-space alerts. Cleanup is not a substitute for a physical storage quota.

Pre-upgrade upload/download capabilities can remain usable until their existing expiry (up to 15/10 minutes). For strict cutover, pause writers and wait out those windows before reopening. Keep the previous release and matching backup; older code serves staging keys and does not preserve the new guarantee. Do not roll back only the image while assuming the same security policy still holds.

## Default resource budgets

All settings below can be tuned in the API environment/Compose env file within validated bounds. Measure VPS capacity before increasing them.

| Setting | Default |
|---|---:|
| `AUTH_IP_REQUESTS_PER_WINDOW` | 100 / login window (900 seconds by default) |
| `AUTH_SUBJECT_REQUESTS_PER_WINDOW` | 20 / login window |
| Existing IP+email login budget | 10 / login window |
| `API_IP_REQUESTS_PER_MINUTE` | 1800 |
| `API_SESSION_REQUESTS_PER_MINUTE` | 600 |
| `API_ANONYMOUS_REQUESTS_PER_MINUTE` | 180 |
| `SSE_USER_CONNECTIONS` | 3 |
| `SSE_LODGE_CONNECTIONS` | 40 |
| `MEDIA_USER_UPLOADS_PER_HOUR` | 24 |
| `MEDIA_LODGE_UPLOADS_PER_HOUR` | 120 |
| `MEDIA_GLOBAL_UPLOADS_PER_HOUR` | 240 |
| `MEDIA_VALIDATION_CONCURRENCY` | 1 across the API deployment |

Auth success clears only the original narrow IP+email budget; it does not clear aggregate IP/subject budgets. Changing email addresses, sessions or IPs cannot reset all applicable budgets. API IP budgets still apply when a client invents a session cookie. Redis counters/expiry are atomic. During Redis failure, bounded local per-process request/login budgets remain; they are not distributed guarantees. SSE/media admission fails closed until Redis recovers. Leases expire independently and are released on completion/disconnect; cancellation cleanup is shielded. Old active streams retain authorization checks, heartbeats, five-minute rotation and safe cursors.

General API bodies are capped at 1 MiB before schema parsing, including streamed/chunked requests. Knowledge multipart uploads retain the 10 MiB file limit plus bounded form overhead. Request-body reception has a 30-second deadline. Caddy additionally caps application bodies at 11 MB and media bodies at 25 MB, with read-header/body timeouts; SSE remains unbuffered. Rejected bodies return short messages rather than echoing the oversized input.

## Browser and offline behaviour

The nonce is generated per request, overwrites any supplied nonce/CSP request header, and is propagated to the server-rendered theme/Next bootstrap scripts. Dynamic HTML is private/no-store and cannot reuse a cached nonce. Inline styles remain permitted for the existing UI libraries; inline scripts and production eval do not. Only self and explicitly configured media origins receive connection/image access. Third-party chat-supplied URLs remain inert.

The public offline document uses a static same-origin external script, so cached HTML needs no live nonce. Service-worker cache version v3 adds only that public script and removes the prior public cache at activation. Private pages/API/RSC/media are still network-only; account/logout queue guards are retained. Recheck launch-device update behaviour and push permission/delivery.

## Verification and remaining deployment acceptance

Run the complete API suite, production frontend build, browser suite and dependency audits. Regression coverage includes forged session/IP-budget attempts, Redis fallback, large/chunked/slow bodies, user/lodge/global resource leases, all supported image formats, fake formats and active PDFs, immutable promotion, legacy rejection, registration retries, safe orphan cleanup, route discovery/inventory and nonce/CSP/offline operation.

The original audit remains a historical baseline, not the final status of this release. Final verification results are recorded below once completed. Live Hostinger TLS/firewall/client-IP routing, SMTP/push/model acceptance, central alerts, physical storage/disk quotas, off-host backup schedules, restore RPO/RTO and privacy/retention acceptance still require the actual installation. This release does not certify the whole application as bug-free or commercially accepted.

Local verification: production Next.js build passed; dependency audits reported zero known vulnerabilities in web and Python dependencies; static QA found all 205 API operations and 25 module pages with no guard issues. The initial full API run passed 1,055 tests and exposed two obsolete source-location assertions; those assertions now follow the shared upload service. The initial browser run passed 120/121 tests; its offline test helper injected a script disallowed by the new CSP. The helper now uses browser automation evaluation, without weakening application CSP; all three targeted offline/CSP regressions pass. The final focused API regression passed 458 tests, including both corrected contract assertions, all new remediation cases, recovery and route-inventory tests. Fresh full-suite verification is required on the committed release in GitHub Actions. Live MinIO checks returned 200 for valid upload, 403 for wrong signed length, 412 for replacement, 400 for wrong checksum and 204 for browser preflight, and passed immutable promotion and metadata-preserving recovery.

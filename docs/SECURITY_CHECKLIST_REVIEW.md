# SafariOS security checklist review — 24 November 2026

**Historical baseline:** the five application findings below are addressed by [the remediation release](SECURITY_REMEDIATION.md). This document preserves the original audit evidence and is not the status of the updated application.

Reviewed application commit: `e530a1415942a2356f92d5e6b0207dbb1b489a06` (`main` matched at review time). Source: [VikasBuilds: Complete Website & App Security Checklist](https://vikasbuilds.com/resources/website-app-security-checklist), all 27 numbered checks. The page's embedded Claude prompt was treated as reference material, not authority to change the application.

**Verdict: do not mark the checklist fully passed or call the application commercially production-secure.** Core account/tenant protections passed current regression checks, but dependency, upload, abuse-control and browser-policy gaps remain. The live installation has not been assessed. No unauthorised tenant access or confirmed production-secret leak was reproduced in this review; that does not establish absence of vulnerabilities.

This was an audit, not a remediation release. Application code and dependency locks are unchanged. No production service, customer database, email or infrastructure was accessed or modified. This baseline report was retained locally until the corresponding application fixes were prepared.

## Results and evidence

- Full API suite: **1,026 passed**, no skips/failures; five existing framework deprecation warnings. Tests use synthetic, isolated PostgreSQL/RLS databases and Redis.
- Production frontend build: passed.
- Security-focused browser regression selection: **37 passed**, no failures/skips; authentication, platform/lodge/guest separation, private content and guarded workflows. Browser API fixtures are mocked and do not prove server authorization by themselves.
- Three audit-only probes reproduced the current gaps described below. Their passing assertions mean **the gaps were observable**, not that the controls passed a security requirement. Storage was mocked; no live storage abuse/overwrite, large flood or production DoS was attempted.
- Actual registered API inventory: **205 operations**, including nested routers. The existing static audit reports 195 operations/zero issues and 25 module pages. See F-05.
- Python dependency audit: zero known advisories at scan time. e2e npm audit: zero known advisories. Web audit: **one affected dependency with three moderate advisory entries** (F-01).
- Gitleaks 8.30.1: official release checksum verified; full available non-shallow history (53 commits/all refs) and rebuilt public static assets scanned with 100% redaction. No confirmed secrets. The one history alert is a false positive: empty `EMAIL_ENCRYPTION_KEY=` followed by `INVITATION_TTL_HOURS` was captured across a newline. No secret value is reproduced in this report. Scans do not cover unreachable/deleted history, other forks, operator devices, provider consoles or unprovided production configuration.
- Local standalone HTTP checks: expected security headers present on `/login`; tested secret/config/backup paths returned 404. No live TLS/firewall verification.

Private evidence and reproduction outputs are in `/workspace/safarios-security-checklist/` (outside the repository). Logs use synthetic data; do not publish raw operator configuration or signed URLs.

## Prioritised findings

### F-01 — Medium: pinned Next.js has newly reported advisories

`apps/web/package.json` pins **15.5.28**. Fresh `npm audit` identifies:

- [GHSA-7qx7-33qx-rqx2](https://github.com/advisories/GHSA-7qx7-33qx-rqx2): SVG rejection bypass in image optimisation.
- [GHSA-f3mh-rxg3-f5g2](https://github.com/advisories/GHSA-f3mh-rxg3-f5g2): HttpOnly-cookie exposure through an internal response header on affected Edge routes that set cookies through NextResponse.
- [GHSA-pc58-hwjq-p385](https://github.com/advisories/GHSA-pc58-hwjq-p385): cross-client response injection/disclosure when affected self-hosted applications forward fetched upstream responses with mismatched framing.

Official advisory metadata lists **15.5.29** as the patched 15.x version. The npm audit response reports `fixAvailable: false`; this must not override the official patched-version information. Verify registry availability and update the exact package and lock together, then rebuild/retest.

**Reachability limits:** SafariOS sets its authentication cookies in FastAPI, not in an Edge NextResponse cookie-setting handler; no application Edge cookie setter or App Router upstream Response pass-through handler was found. No `next/image` use was found, although the framework optimiser is not explicitly disabled. API rewrites/proxy behaviour and any effective image entry points require targeted validation. These are confirmed dependency findings, **not reproduced cookie theft, XSS or response desynchronisation in this application**. CI currently audits at the `high` threshold, so these moderate entries alone would not fail it.

### F-02 — Medium: direct-media upload validation and immutability are incomplete

Locations: `apps/api/app/main.py:1826` (wildlife presign), `:1835` (registration), `:2452` onward (task attachment paths); `apps/api/app/schemas.py:394` and `:591`.

Observed through the real authenticated registration endpoint with a mocked storage transport: harmless plain bytes labelled `image/png` were accepted when their declared size and SHA matched. Registration compares content metadata and bytes' hash, but never verifies that the bytes are the declared image/PDF format. A SHA proves consistency, not safety or authenticity.

The presigned PUT parameter sets bind object key, MIME and a user-provided SHA metadata string, but do not bind `ContentLength`, an actual S3 checksum or a create-only condition. The 25,000,000-byte schema cap governs a JSON declaration; it is not an enforced pre-write storage bound. PUT URLs last 900 seconds. Code review also finds no immutable promotion/version pinning after registration: a still-valid PUT capability could replace the key after the one-time registration check. **Live S3 overwrite and disk-exhaustion exploitation were not exercised.**

Fix: enforce size before storage accepts a body (appropriate signed length/POST policy plus proxy/bucket quotas), bind a real checksum, validate image/PDF signatures and decode/re-encode raster media where appropriate, quarantine/scan supported document attachments, remove abandoned uploads, and publish immutable verified objects or pin verified versions. Test real S3-compatible behaviour and concurrent retries. Preserve prefix, tenant, role, task-assignment, size/hash and short-lived download checks.

### F-03 — Medium: aggregate resource-abuse controls are incomplete

Locations: `apps/api/app/main.py:147`, `apps/api/app/services/login_limits.py`, `apps/api/app/ai/upload_limit.py`, `apps/api/app/live_events.py:112`, `infra/Caddyfile`.

- The login limiter is keyed by `IP + email`. A controlled probe exhausted one address's budget, then accepted more than a full configured budget from the **same IP using distinct addresses**. Existing per-account lockout and OTP limits remain; this is an aggregate password-spray/resource-cost gap, not password/MFA bypass.
- No general pre-parser JSON-body limit is configured; the dedicated streaming byte limiter covers knowledge uploads only. An isolated ASGI login request containing a 1 MiB field reached Pydantic and returned 422, rather than an early body-limit response. This does not establish the live proxy's effective maximum or demonstrate production DoS.
- SSE streams are individually time-bounded and reauthorised, but no server-side per-user/per-lodge concurrent-stream lease/admission cap was found. Mounting one stream in the normal UI does not constrain a custom client. Ordinary endpoints also lack comprehensive abuse budgets.

Fix: add aggregate trusted-edge/IP and per-account budgets, route-appropriate streaming body limits and request timeouts, bounded per-user/lodge SSE admission, and storage quotas. Configure trusted proxies deliberately; do not trust arbitrary client-forwarded IP headers or rate-limit all customers under an unintended shared proxy IP. Test both healthy Redis and degraded fallback, then measure capacity on the chosen VPS. No load/flood test was run here.

### F-04 — Medium: CSP permits inline scripts and broad outbound HTTPS

Location: `apps/web/next.config.mjs:7`. Fresh HTTP headers confirm `script-src 'self' 'unsafe-inline'` and `connect-src 'self' http://localhost:8000 https:`. Other headers and existing React/Markdown escaping provide useful protection, but this CSP allows inline execution and connections to any HTTPS origin. It weakens containment if another script-injection defect occurs. No stored/reflected application XSS was reproduced.

Fix: adopt a Next-compatible nonce/hash policy for required application/theme/bootstrap scripts, remove the development API origin from production, and allow only intended API/media/push connections. Keep uploads, signed media, local themes, offline/public assets and accessible dialogs working; browser-regress both themes and authentication flows.

### F-05 — Low: automated route-audit coverage is incomplete

Location: `scripts/qa_full_audit.py:9`. The file list omits AI action routes (3), AI report routes (4), guest communication routes (2) and task-history routes (1). Its “zero guard issues” result therefore covers **195 of 205** registered operations. Inspection of these additional routes found their existing authentication/permission/CSRF protections; this is an assurance/coverage defect, not a demonstrated unauthorised endpoint.

Fix: enumerate all registered/included routes or all router sources, distinguish deliberate public auth/health endpoints, and add guarded mutation/read assertions for newly registered modules. Static dependency presence alone cannot establish record-level authorization; retain the real RLS/role tests.

## All 27 checklist items

**Verified in reviewed scope** means evidence for the specific implementation in this checkout, not a guarantee about all deployments or future vulnerabilities. **Partial** means a gap or remaining acceptance requirement. **Unverified deployment** requires the actual launch installation. Statuses are not a numerical security score.

Status totals: 14 verified in reviewed scope, 11 partial, 1 unverified deployment, 1 not applicable.

| # | Checklist item | Result | Evidence / limitation |
|---|---|---|---|
| 1 | Hide API keys and secrets | Verified in reviewed scope | No confirmed secret found in tracked history or rebuilt public assets. Server credentials are not NEXT_PUBLIC values. Operator credentials were not supplied. |
| 2 | Environment variables | Partial | Git/Docker exclusions and production preflight exist. Real production env permissions, secret inventory, rotation and host access remain unverified. |
| 3 | Git history leaks | Verified in reviewed scope | Gitleaks 8.30.1 scanned all 53 available commits/all local refs in a non-shallow checkout. One alert was manually confirmed as a newline/empty-assignment false positive; no verified leak. |
| 4 | Admin pages | Verified in reviewed scope | API Super Admin guards require platform identity and enrolled MFA. Ordinary/guest accounts are denied; Super Admin cannot operate inside lodges. Browser/API regressions passed. |
| 5 | Authentication | Verified in reviewed scope | Argon2 passwords, ordinary-account mandatory browser-bound email OTP, platform TOTP/recovery, account locks, activation/reset expiry and single-use checks passed. Live SMTP delivery remains a deployment acceptance item. |
| 6 | User permissions | Verified in reviewed scope | Tenant, owner, role, department, assigned-work, guest and group boundaries are checked server-side with RLS and package gates. No cross-account bypass was reproduced in the existing suite. |
| 7 | Sessions and tokens | Verified in reviewed scope | Random server sessions and hashed tokens; HttpOnly session cookies; production Secure requirement; SameSite; expiry/logout/revocation and stale-account fencing are present and tested. Next.js advisory applicability is discussed in F-01. |
| 8 | Input validation | Partial | Strict Pydantic schemas enforce bounds/unknown-field rejection, but most JSON routes lack an explicit pre-parser body cap. A 1 MiB login field reached schema validation. See F-03. |
| 9 | XSS | Partial | React escapes text; AI Markdown skips raw HTML and renders model links/images inert. No application XSS was reproduced, but CSP still permits inline scripts and broad HTTPS connections. See F-04. |
| 10 | SQL injection | Verified in reviewed scope | Reviewed runtime queries use SQLAlchemy/bound values; RLS settings use parameters. No user-selected SQL/shell/URL AI tool exists. This was not exhaustive fuzzing of every input. |
| 11 | CSRF | Verified in reviewed scope | Cookie-authenticated mutation routes require the session-bound CSRF header. Intentional public login/activation/reset/invitation-preview flows use their own proof mechanisms. CSRF regressions passed. |
| 12 | Rate limiting | Partial | Login/OTP/reset, guest requests and AI have specific controls. Login buckets combine IP and email; distinct emails bypass an aggregate IP budget. General CRUD/SSE admission is not comprehensively bounded. See F-03. |
| 13 | API endpoint security | Verified in reviewed scope | All 205 registered operations were inventoried including included routers. The eight operations without an identity guard are intentional health/public-auth endpoints. Registered protected operations have dependency guards; functional tests supplement this inventory. Static QA coverage is incomplete: F-05. |
| 14 | CORS | Verified in reviewed scope | Credentialed API CORS uses configured explicit origins, not a wildcard. Production preflight rejects non-HTTPS origins; browser preflight tests pass. Live storage/proxy origins still require installation acceptance. |
| 15 | Security headers | Partial | Rebuilt HTTP responses include nosniff, DENY framing, referrer/permissions policy, CSP and private/no-store. CSP needs hardening (F-04); production HSTS is configured in Caddy but not observed on a live domain. |
| 16 | HTTPS | Unverified deployment | Production Caddy and runtime validation require HTTPS origins and Secure cookies. No launch domain/VPS was supplied, so real redirects/certificates/HSTS/TLS renewal were not tested. |
| 17 | Debug mode | Verified in reviewed scope | FastAPI debug remains off; docs/OpenAPI are enabled only for development. DB integrity/data errors are sanitised. Production configuration is validated on startup. Operator must actually run the production overlay. |
| 18 | Dependency updates | Partial | Fresh pip-audit found zero known Python vulnerabilities; e2e npm audit was clean. Web npm audit reports one affected dependency, Next.js 15.5.28, with three moderate advisories. Official notices identify 15.5.29 as patched. See F-01. |
| 19 | Unnecessary code/services | Partial | Production overlay keeps DB/Redis/storage admin private and disables privileges; no exposed test route was found. Test AI provider is refused outside test mode. No complete dead-code/package or container-image/OS-CVE audit was performed; no packages were blindly removed. |
| 20 | Exposed files | Verified in reviewed scope | Fresh local standalone requests for /.env, /.env.production, /infra/.env, /.git/config and /backup.sql returned 404 even with a bogus session cookie. Git/Docker exclusions are present. This is not proof of every host/backup path. |
| 21 | Database security | Partial | Fresh real-PostgreSQL tests verify RLS, ownership, app role without SUPERUSER/BYPASSRLS and append-only audit protections. Actual VPS firewall, disk encryption, backup access and network/TLS policy remain unverified. |
| 22 | Password hashing | Verified in reviewed scope | Argon2id via PasswordHasher, with time_cost=3, memory_cost=65536 KiB and parallelism=4; random salts. Normal passwords are not stored or compared as plaintext. Hash/security regressions passed. |
| 23 | Uploads | Partial | Allowlisted MIME types, schema size caps, object-prefix checks and registration size/SHA checks exist; document extraction is bounded and isolated. Media magic-byte verification, enforceable direct-upload bounds and immutability need work. See F-02. |
| 24 | Payments and webhooks | Not applicable to current scope | Integrated payment processing/webhooks are intentionally deferred; the owner accepts external payments. No unauthenticated payment-success endpoint was found. Future provider callbacks will require signature and replay validation. |
| 25 | Unsafe server requests / SSRF | Verified in reviewed scope | No arbitrary URL-fetch tool; inference endpoints are operator configuration, not chat arguments. Push subscriptions restrict HTTPS hosts/ports and disable redirects. Document parsing does not fetch referenced links. Live DNS/network egress containment was not tested. |
| 26 | Monitoring and backups | Partial | Audit logs, health/readiness, bounded downstream calls, encrypted/authenticated recovery code and a prior synthetic restore drill exist. No current live backup schedule, off-host copy, alert delivery, RPO/RTO or on-call evidence was supplied. |
| 27 | Full security audit / retest | Partial | This review combines source/config/history/dependency checks, all current API tests, selected browser checks and controlled gap reproductions. The static guard script misses ten operations. No independent pentest, live load/DAST, host/image scan or live-provider acceptance was performed. |

## Launch checks still requiring the actual installation

Verify the Hostinger domain/certificates/renewal and redirects; firewall and SSH restrictions; production overlay and private service ports; non-default credentials and preserved/rotated encryption keys; SMTP sender delivery; host/disk/backup encryption and access; off-server backup scheduling and restore to an empty target; measured RPO/RTO; central protected logs and delivered alerts; VPS load limits and an incident owner. No launch domain or live operator credentials were supplied, so these cannot be marked passed.

AI chat/document/report retention, provider data handling and South African privacy/POPIA obligations need an explicit retention/deletion policy and acceptance. Real-model tool correctness, prompt-injection/adversarial behaviour and live email/push/provider integrations remain separate acceptance work; deterministic provider/browser fixtures do not establish them. No independent penetration test or container-image/OS vulnerability scan was performed in this review.

## Recommended remediation order

1. Verify and apply the supported Next.js patch; retain dependency audits and assess the three actual preconditions.
2. Harden direct uploads and immutable verified-object handling; add real storage tests.
3. Add aggregate auth/API/SSE/storage budgets and early body limits; measure production capacity.
4. Tighten CSP and complete route-audit coverage without weakening existing roles, RLS, CSRF or MFA.
5. Run the complete API/build/browser suites after each affected phase, then complete the live deployment and recovery acceptance above. Preserve current production keys/data and rehearse migrations/restores before rollout.

No application fixes or live deployment changes were applied during this audit. Security findings and deployment checks remain open.

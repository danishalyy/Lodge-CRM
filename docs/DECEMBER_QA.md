# Login and reliability checks — 7 December 2026

This is a targeted reliability release. It preserves tenant RLS, account/role/assignment checks, package gating, CSRF, audit history, email verification and Super Admin MFA. It does not certify that every possible defect is absent.

## Fixes

- Missing or invalid sign-in email configuration returns an allowlisted error code. The UI explains that email verification is unavailable; arbitrary server errors still stay private. Passwords alone never grant ordinary account access.
- Shared forms fence repeated submits until completion and permit a deliberate retry after failure. API and connection errors appear inside the active form, including drawers whose page-level errors were previously obscured. Chat keeps its existing accessible error/retry panel without duplicating alerts.
- Staff Guest Requests now uses eight readable request-type choices with the exact API values. The previous free-text field rejected natural entries such as “Housekeeping” and suggested unsupported types.
- Populated Feedback creation and listing now resolve guest names through the existing tenant-scoped session. A missing helper previously raised a server error while recording the event summary. Create/read/resolve regressions cover feedback, complaints and compliments; CI now also rejects undefined Python references.
- Local setup and acceptance commands consistently load `infra/.env`. The guide now explains mandatory sign-in email rather than suggesting development activation links replace email codes.
- Live HTTP smoke checks support emailed OTP as well as platform authenticator sign-in, hide codes at the terminal, avoid printing challenge response bodies, and verify sign-out. Acceptance refuses to call skipped integration/authentication checks a full pass.
- Removed the unreferenced knowledge-upload middleware superseded by the shared request limiter. Existing limiter coverage remains; migrations, requirements documents, operational records and working modules were retained.

## Diagnose a laptop installation

From the project root:

```sh
docker compose --env-file infra/.env -f infra/docker-compose.yml exec api python -m app.ops.diagnose
```

This read-only command checks email/encryption configuration, migrations, the restricted database role, Redis, worker/scheduler heartbeat and the storage bucket. It prints safe guidance and exits nonzero when a check fails. It does not send email, print secrets or change data. A heartbeat may take up to a minute after startup. Configuration checks do not prove that Gmail accepts the sender credentials or that an email reaches an inbox.

Follow [local setup](../LOCAL_SETUP.md) and [email sign-in](EMAIL_SIGN_IN.md). Keep the existing environment file, encryption keys and volumes. After correcting configuration, rebuild/recreate services using:

```sh
docker compose --env-file infra/.env -f infra/docker-compose.yml up -d --build
```

Do not delete volumes or regenerate keys to repair login. The screenshot alone cannot establish the exact failure in another installation; diagnostics and its logs are needed to distinguish missing SMTP, a failed migration, an unavailable API or another local fault.

## Functional verification

The complete API suite uses isolated real PostgreSQL databases, the restricted application role and Redis. It covers authentication/activation, email codes, platform MFA/recovery, role/package/tenant boundaries, workflow transitions, concurrent writes, reports, notifications, AI authorization, uploads and recovery. The static guard inventory covers all 205 registered API operations and all 25 lodge module pages.

The browser suite covers login, activation, MFA, lodge registration, guest creation/profile editing, form feedback, account switching, permissions, boards, offline queues, live invalidations and explicit AI action confirmation. Most browser cases use controlled API fixtures; these complement API authorization tests rather than replacing them.

The additional `e2e/run_live_stack.py` runner starts an actual API, Celery worker/beat and local SMTP capture against a newly created database and storage bucket. It builds the production frontend and runs `live-workflows.cjs` through the real same-origin API proxy. No API responses or authentication proofs are fabricated. The run visits all 25 lodge modules, creates operational records, follows a delivered staff invitation in another browser, activates the account with its own password, and verifies subsequent delivered-code sign-in and platform denial.

The staff browser dismisses the welcome tour and signs out through the account menu before signing back in. The Lodge Admin assigns a new task to that employee. The test checks the recipient's inbox and verifies that an unrelated task stays hidden. The employee uses **Accept task**, **Start** and **Mark done**. After each action the administrator independently reads the saved status, then reloads the task list, opens the completed task and checks all four history entries in order. The runner also checks registration, activation and owner sign-in for Basic, Standard and Premium in separate browser sessions.

The seeded Lodge Admin deliberately has no linked staff profile. Ranger's personal schedule must retain its existing staff-profile requirement; the runner recognizes only that specific setup response. It does not turn a missing profile into tenant-wide schedule access. Other unexpected HTTP failures and browser exceptions fail the run.

## Non-functional verification

- Production TypeScript/build checks and fresh Python/npm dependency audits.
- CSP/nonces, request budgets/body limits, SSE admission, upload integrity and existing security regressions.
- Viewport/overflow checks at 375, 768, 1366 and 1440 pixels in both themes, plus the browser suite's automated accessibility checks. These are not comprehensive accessibility certification.
- An additional bounded performance smoke through the running proxy: 40 authenticated reads across five collections, four concurrent workers, recording median and p95 latency. This is a correctness/latency sample on the test computer, not a Hostinger capacity, stress or endurance benchmark.

Final committed-release full-suite results are available in the repository's **Verify** GitHub Actions run. Test artifacts contain only synthetic data and remain outside source control; do not publish private configuration or captured sign-in emails.

## Observed local results

The expanded live run passed 51 checks with 18 successful creation flows, all three lodge packages, the staff assignment workflow and all seven diagnostics. There were zero unexpected HTTP failures, failed creates or JavaScript exceptions. The seeded admin lacked a Ranger profile as expected. Four concurrent readers made 40 requests with a median of 84 ms and p95 of 120 ms. This small sample does not establish capacity under sustained production traffic.

The earlier disposable-stack run passed 46 checks, including 17 successful record creations, delivered invitation/activation and staff email-code sign-in, real wildlife photo upload/verification, all 25 module routes and the layout sweep. It recorded zero unexpected HTTP failures and zero JavaScript exceptions. The intentionally unlinked Ranger profile produced its expected setup response. All seven running-stack diagnostic checks passed. The 40-read/four-worker sample measured 67 ms median and 87 ms p95 on this cloud test machine; these are not production performance guarantees. Five targeted browser regressions passed after the form, request-type and chat-summary fixes.

## Repeat the tests

Install the locked API, frontend and e2e dependencies in a development workspace. Set `TEST_DATABASE_ADMIN_URL` and a dedicated `REDIS_URL` for API integration tests, then run:

```sh
cd apps/api
python -m pytest -q -p no:cacheprovider --tb=short
```

From the project root:

```sh
npm --prefix apps/web run build
npm --prefix e2e test
python scripts/qa_full_audit.py
```

For real browser/database/mail testing, provide **dedicated test services** through `TEST_DATABASE_ADMIN_URL`, `REDIS_URL`, `OBJECT_STORAGE_ENDPOINT`, `OBJECT_STORAGE_ACCESS_KEY` and `OBJECT_STORAGE_SECRET_KEY`. PostgreSQL must support the project's pgvector migration. Install the e2e Chromium revision and leave loopback ports 8107 and 3109 free, then run:

```sh
python e2e/run_live_stack.py
```

The runner reuses the integration suite's unique database/role provisioning, captures SMTP locally, creates only its own randomly named bucket, and tears down its child processes, database/role and bucket. Credentials and captured email are removed at teardown. It keeps private build/browser/results logs for investigation. Do not run it against customer services or alongside another build of the same checkout. `npm --prefix e2e run test:live` is the lower-level browser driver for an already provisioned disposable stack; its private `SAFARIOS_QA_CONFIG` must explicitly opt in and name the synthetic lodge/account and local mailbox.

## Remaining installation acceptance

Real Gmail/business SMTP delivery, external model/provider behavior, Hostinger TLS/firewall/proxy configuration, production-sized load/endurance, backup schedules/restore objectives and privacy/retention acceptance require the actual launch environment. Those checks are not established by a local test run. Booking, accounting, GPS and messaging providers have not been selected; this release does not claim those external integrations are complete.

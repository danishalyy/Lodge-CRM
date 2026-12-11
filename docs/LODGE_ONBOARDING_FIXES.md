# Lodge registration and account handover fixes

This release targets the reported package selector, valid-email registration and Lodge Admin sign-in problems. It preserves Super Admin MFA, mandatory ordinary-account email verification, CSRF, tenant RLS, package gating and separate platform/lodge identities. No existing customer records or encryption keys are migrated or replaced.

## Confirmed defects and changes

- **Package keyboard selection:** the wizard intercepted Enter from the native package selector and advanced to the next step. It now handles text-field continuation separately and prevents implicit submission before the administrator step. Options show the package name; the description remains below the selector.
- **Unavailable packages:** failed catalog requests previously left an unexplained empty selector. Loading/error states, retry and guarded continuation now use only the server-returned active catalog. Draft property fields and a still-available package choice are preserved when retrying. The API also refuses inactive packages.
- **Valid address versus existing account:** a syntactically valid address already assigned to an account is now reported as an account conflict under the email field. It is not labelled an invalid address. Existing identities are never silently promoted or attached to another lodge. Multi-lodge ownership continues to use the explicitly assigned Group Admin role.
- **Identity validation:** lodge/admin names are trimmed before length and uniqueness checks, and the form mirrors required minimum lengths. Hidden invalid wizard steps are revealed and focused. Correcting the last highlighted field clears the stale validation summary.
- **Invitation handover:** new registrations and resends clear previous development activation links. An old lodge's link must never remain displayed when a subsequent invitation is delivered by email. Invitation configuration failure has a safe, actionable message and the transaction leaves no partial lodge/admin behind.
- **Sign-in factors:** editing credentials clears an unfinished authenticator/recovery step belonging to the previous credentials. Credentials are read-only while authentication is pending. Existing passwords accepted by the API's ten-character login contract can reach verification; newly chosen/changed passwords still require at least twelve characters. No email-code or Super Admin authenticator requirement was removed.
- **Subscription date mismatch:** membership/dashboard/platform labels used the server date while authorization used the lodge's business date. That could mark a new lodge Pending in the UI after local midnight even when its API access was active. These labels now use the same lodge calendar, including South Africa.
- **Email readiness:** registration warns before property entry when sender/transport/encryption configuration needs attention, with a link to platform email settings. Settings distinguish a present sender address from usable sign-in email configuration. This check does not authenticate against Gmail or prove inbox delivery.

## Verification

The real API suite includes nine combinations of Basic/Standard/Premium and valid Gmail/business address formats, including plus addressing and an apostrophe. Each registers a lodge, decrypts only its synthetic test invitation, activates the independent owner, completes password-plus-email-code login, and verifies platform/foreign-lodge denial. Further regressions cover duplicate account rollback, inactive plans, bad email configuration, whitespace and business-date boundaries in Johannesburg, Karachi and New York.

The disposable live-stack runner now provisions an independent Super Admin with a real authenticator secret. `e2e/lodge-onboarding.cjs` signs in through the browser with password and TOTP, then registers **all three packages through the actual UI/API**. For each it checks the saved subscription, captures a genuinely dispatched invitation through the local SMTP server, activates a separate owner browser, signs out through the UI, and completes a fresh password-and-delivered-code sign-in. It also verifies platform and cross-lodge access remain denied.

The extended live run passed 49 recorded checks, including the earlier operational workflows and photo upload. It had zero unexpected HTTP failures or JavaScript exceptions; its one specifically expected setup response is the seeded non-ranger account's missing personal ranger profile. All running-stack diagnostics passed. Test mail is captured locally; these are not claims of delivery into a real Gmail/business inbox. Private credentials, captured mail, the test database/role and its storage bucket are removed at teardown.

The complete local API run passed 1,095 tests. Focused onboarding tests passed after isolating their clients from unrelated startup side effects. Production builds, browser regressions and the committed release's full API/browser checks are recorded in GitHub Actions **Verify**. The additional browser cases cover keyboard selection, catalog outage/retry, valid-address conflicts, factor reset, legacy credential compatibility, stale invitation links and email setup guidance.

Repeat the live test with dedicated PostgreSQL/Redis/S3 test services and locked dependencies using `python e2e/run_live_stack.py`, as described in [the QA runbook](DECEMBER_QA.md). Do not run another frontend build against the same checkout while its browser suite is using the compiled output.

## Updating an installation

Update the project source, retain the existing ignored `infra/.env` and persistent Docker volumes, then rebuild from the repository root:

```sh
docker compose --env-file infra/.env -f infra/docker-compose.yml up -d --build
docker compose --env-file infra/.env -f infra/docker-compose.yml exec api python -m app.ops.diagnose
```

Refresh the browser after rebuilding. Super Admin can review sender configuration and actual invitation delivery status in **Platform Settings → Email delivery**. An invitation must be activated before its owner can sign in. Gmail requires a working App Password; business SMTP requires its provider's settings. Worker and beat must be running for invitations and codes to leave the outbox. Do not delete volumes, regenerate existing encryption keys or reuse a platform account as a lodge login to work around an error.

The earlier test totals did not establish commercial production readiness. These fixes add the previously missing complete registration handover coverage. Live sender/inbox delivery, the user's laptop configuration and Hostinger deployment still require validation with the actual installation; no test run establishes the absence of every possible defect.

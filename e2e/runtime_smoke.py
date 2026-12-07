"""Live, non-destructive HTTP smoke checks; supports both sign-in policies."""

import getpass
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request


def run_smoke(base, email, password, *, otp=None, email_code_provider=None):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def request(path, method="GET", body=None, headers=None):
        req = urllib.request.Request(
            base.rstrip("/") + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", **(headers or {})},
            method=method,
        )
        try:
            response = opener.open(req, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = None
            return response.code, payload

    def expect(status, expected, action):
        if status != expected:
            # Never echo response bodies: pending challenges contain private tokens.
            raise RuntimeError(f"{action} returned HTTP {status}; expected {expected}")

    expect(request("/health")[0], 200, "Health check")
    expect(request("/api/v1/auth/me")[0], 401, "Anonymous account check")
    payload = {"email": email, "password": password}
    if otp:
        payload["otp"] = otp
    status, result = request("/api/v1/auth/login", "POST", payload)
    if status == 202:
        if not email_code_provider:
            raise RuntimeError(
                "Email verification is pending. A delivered code is required; password alone never creates a session."
            )
        if not isinstance(result, dict) or result.get("status") != "email_otp_required":
            raise RuntimeError("Unexpected sign-in challenge")
        code = email_code_provider()
        if (
            not isinstance(code, str)
            or len(code) != 6
            or not code.isascii()
            or not code.isdigit()
        ):
            raise RuntimeError("A six-digit email code is required")
        status, _ = request(
            "/api/v1/auth/login",
            "POST",
            {
                **payload,
                "email_challenge": result["challenge_token"],
                "email_code": code,
            },
        )
    expect(status, 200, "Sign-in")
    try:
        status, me = request("/api/v1/auth/me")
        expect(status, 200, "Authenticated account check")
        if not isinstance(me, dict) or "memberships" not in me:
            raise RuntimeError("Invalid account response")
        expect(
            request("/api/v1/auth/login", "POST", {**payload, "unknown_field": True})[
                0
            ],
            422,
            "Unknown-field rejection",
        )
        return {"status": "passed", "platform": bool(me.get("is_super_admin"))}
    finally:
        csrf = next((cookie.value for cookie in jar if cookie.name == "lodge_csrf"), "")
        expect(
            request("/api/v1/auth/logout", "POST", headers={"X-CSRF-Token": csrf})[0],
            200,
            "Sign-out",
        )
        expect(request("/api/v1/auth/me")[0], 401, "Session revocation")


def main():
    email, password = os.getenv("E2E_ADMIN_EMAIL"), os.getenv("E2E_ADMIN_PASSWORD")
    if not email or not password:
        raise SystemExit(
            "Set E2E_ADMIN_EMAIL and E2E_ADMIN_PASSWORD for a dedicated test account."
        )

    def code():
        if not sys.stdin.isatty():
            raise RuntimeError(
                "Email verification needs an interactive terminal. Run this script directly and enter the code delivered to the test account."
            )
        return getpass.getpass("Email sign-in code (hidden): ").strip()

    try:
        run_smoke(
            os.getenv("E2E_BASE_URL", "http://localhost:8000"),
            email,
            password,
            otp=os.getenv("E2E_ADMIN_OTP"),
            email_code_provider=code,
        )
    except (RuntimeError, OSError) as error:
        raise SystemExit(str(error)) from None
    print("Live sign-in, schema and sign-out smoke checks passed")


if __name__ == "__main__":
    main()

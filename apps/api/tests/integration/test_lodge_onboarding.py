"""Complete real registration -> invitation -> activation -> Lodge Admin sign-in."""

import re
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.config import settings
from app.models import (
    User,
    Lodge,
    Plan,
    Subscription,
    AccountEmail,
)
from app.email_service import decrypt_payload
from app.security import encrypt_mfa_secret


@pytest.fixture
def registrar(account, monkeypatch):
    from app.main import app

    monkeypatch.setattr(settings, "smtp_host", "smtp.fixture.invalid")
    monkeypatch.setattr(settings, "smtp_from_email", "sender@example.com")
    secret = pyotp.random_base32()
    with account["owner"]() as db:
        admin = User(
            email=uuid4().hex + "@example.com",
            full_name="Platform QA",
            password_hash=account["user"].password_hash,
            is_super_admin=True,
            mfa_enabled_at=datetime.now(timezone.utc),
            mfa_secret_encrypted=encrypt_mfa_secret(secret),
        )
        db.add(admin)
        db.commit()
    with closing(TestClient(app)) as client:
        r = client.post(
            "/api/v1/auth/login",
            json={
                "email": admin.email,
                "password": account["password"],
                "otp": pyotp.TOTP(secret).now(),
            },
        )
        assert r.status_code == 200, r.text
        yield client, {"X-CSRF-Token": client.cookies["lodge_csrf"]}, app


def payload(package="Basic", email=None):
    return {
        "name": " Onboarding " + uuid4().hex + " ",
        "admin_name": " QA Lodge Owner ",
        "admin_email": email or uuid4().hex + "@example.com",
        "timezone": "Africa/Johannesburg",
        "package": package,
        "start_date": date.today().isoformat(),
        "expiry_date": (date.today() + timedelta(days=365)).isoformat(),
    }


@pytest.mark.parametrize("package", ["Basic", "Standard", "Premium"])
@pytest.mark.parametrize(
    "address",
    [
        "Owner+{}@gmail.com",
        "front.office+{}@safari-lodge.co.za",
        "o'connor.{}@lodge-business.com",
    ],
)
def test_registered_admin_activates_and_signs_in_with_valid_email(
    account, registrar, package, address
):
    client, csrf, app = registrar
    body = payload(package, address.format(uuid4().hex))
    r = client.post("/api/v1/platform/lodges", headers=csrf, json=body)
    assert r.status_code == 200, r.text
    lid = r.json()["id"]
    assert r.json()["activation_email_queued"] and r.json()["activation_token"] is None
    with account["owner"]() as db:
        target = db.scalar(
            select(User).where(User.email == body["admin_email"].lower())
        )
        assert target and not target.is_active and not target.is_super_admin
        assert db.get(Subscription, lid).package == package
        assert db.get(Lodge, lid).name == body["name"].strip()
        mail = db.scalar(
            select(AccountEmail).where(
                AccountEmail.user_id == target.id, AccountEmail.kind == "invitation"
            )
        )
        token = re.search(
            r"/activate#token=([^\s]+)", decrypt_payload(mail.encrypted_payload)["body"]
        ).group(1)
    password = "An independent Lodge Admin password 123!"
    with closing(TestClient(app)) as owner:
        activation = owner.post(
            "/api/v1/auth/activate", json={"token": token, "password": password}
        )
        assert activation.status_code == 200, activation.text
        me = owner.get("/api/v1/auth/me").json()
        assert (
            me["memberships"][0]["lodge_id"] == lid
            and me["memberships"][0]["package"] == package
        )
        assert not me["is_super_admin"]
        assert owner.get("/api/v1/platform/lodges").status_code == 403
        owner.cookies.clear()
        login = owner.post(
            "/api/v1/auth/login",
            json={"email": body["admin_email"], "password": password},
        )
        assert login.status_code == 202, login.text
        assert owner.get("/api/v1/auth/me").status_code == 401
        with account["owner"]() as db:
            email = db.scalar(
                select(AccountEmail)
                .where(
                    AccountEmail.user_id == target.id, AccountEmail.kind == "login_otp"
                )
                .order_by(AccountEmail.created_at.desc())
            )
            code = re.search(
                r"code is (\d{6})", decrypt_payload(email.encrypted_payload)["body"]
            ).group(1)
        verified = owner.post(
            "/api/v1/auth/login",
            json={
                "email": body["admin_email"],
                "password": password,
                "email_challenge": login.json()["challenge_token"],
                "email_code": code,
            },
        )
        assert verified.status_code == 200, verified.text
        assert owner.get(f"/api/v1/lodges/{lid}/dashboard").status_code == 200
    assert client.get(f"/api/v1/lodges/{lid}/dashboard").status_code == 403


def test_existing_valid_email_has_specific_conflict_and_no_partial_lodge(
    account, registrar
):
    client, csrf, _ = registrar
    body = payload(email=account["user"].email)
    r = client.post("/api/v1/platform/lodges", headers=csrf, json=body)
    assert r.status_code == 409 and r.json()["detail"] == {"code": "ADMIN_EMAIL_IN_USE"}
    with account["owner"]() as db:
        assert not db.scalar(select(Lodge.id).where(Lodge.name == body["name"].strip()))


def test_inactive_package_cannot_be_assigned(account, registrar):
    client, csrf, _ = registrar
    with account["owner"]() as db:
        original = db.get(Plan, "Premium").is_active
        db.get(Plan, "Premium").is_active = False
        db.commit()
    try:
        r = client.post(
            "/api/v1/platform/lodges", headers=csrf, json=payload("Premium")
        )
        assert r.status_code == 422 and r.json()["detail"] == {
            "code": "PACKAGE_UNAVAILABLE"
        }
    finally:
        with account["owner"]() as db:
            db.get(Plan, "Premium").is_active = original
            db.commit()


def test_bad_email_transport_is_explained_without_persisting_lodge(
    account, registrar, monkeypatch
):
    client, csrf, _ = registrar
    monkeypatch.setattr(settings, "smtp_use_tls", True)
    monkeypatch.setattr(settings, "smtp_use_ssl", True)
    body = payload()
    r = client.post("/api/v1/platform/lodges", headers=csrf, json=body)
    assert r.status_code == 503 and r.json()["detail"] == {
        "code": "INVITATION_EMAIL_UNAVAILABLE"
    }
    with account["owner"]() as db:
        assert not db.scalar(select(Lodge.id).where(Lodge.name == body["name"].strip()))
        assert not db.scalar(select(User.id).where(User.email == body["admin_email"]))


@pytest.mark.parametrize(
    "zone,instant,business_day",
    [
        ("Africa/Johannesburg", "2026-12-11T22:30:00+00:00", "2026-12-12"),
        ("Asia/Karachi", "2026-12-11T20:30:00+00:00", "2026-12-12"),
        ("America/New_York", "2026-12-12T02:30:00+00:00", "2026-12-11"),
    ],
)
def test_membership_and_dashboard_use_same_lodge_calendar(
    account, monkeypatch, zone, instant, business_day
):
    from app.services import clock

    fixed = datetime.fromisoformat(instant)

    class Clock:
        @classmethod
        def now(cls, zone=None):
            return fixed

    monkeypatch.setattr(clock, "datetime", Clock)
    day = date.fromisoformat(business_day)
    with account["owner"]() as db:
        db.get(Lodge, account["lodge"].id).timezone = zone
        sub = db.get(Subscription, account["lodge"].id)
        sub.start_date = day
        sub.expiry_date = day + timedelta(days=365)
        db.commit()
    result = account["client"].get("/api/v1/auth/me")
    assert result.status_code == 200
    assert result.json()["memberships"][0]["subscription_status"] == "Active"
    dashboard = account["client"].get(f"/api/v1/lodges/{account['lodge'].id}/dashboard")
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["subscription"]["status"] == "Active"


@pytest.mark.parametrize("issue", ["none", "tls_conflict", "invalid_key"])
def test_platform_email_reports_real_configuration_readiness(
    account, registrar, monkeypatch, issue
):
    client, _, _ = registrar
    if issue == "tls_conflict":
        monkeypatch.setattr(settings, "smtp_use_tls", True)
        monkeypatch.setattr(settings, "smtp_use_ssl", True)
    elif issue == "invalid_key":
        monkeypatch.setattr(
            settings, "email_encryption_key", "synthetic-invalid-encryption-key"
        )
    r = client.get("/api/v1/platform/email")
    assert r.status_code == 200
    assert r.json()["sign_in_email_ready"] == (issue == "none")
    assert "synthetic-invalid-encryption-key" not in r.text

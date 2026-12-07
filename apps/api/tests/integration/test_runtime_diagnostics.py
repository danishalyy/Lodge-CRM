"""Operator diagnostics use the real restricted role and never echo configuration."""

import json
from unittest.mock import Mock

from app.config import settings
from app.ops.diagnose import diagnose


def test_diagnostics_accept_migrated_restricted_database(api, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.fixture.invalid")
    monkeypatch.setattr(settings, "smtp_from_email", "sender@example.com")
    broker, storage = Mock(), Mock()
    broker.get.return_value = b"ready"
    with api[2]() as db:
        result = diagnose(db, broker, storage, "synthetic-bucket")
    assert result["status"] == "ready"
    assert all(value == "ok" for value in result["checks"].values())
    assert result["next_steps"] == []
    storage.head_bucket.assert_called_once_with(Bucket="synthetic-bucket")


def test_diagnostics_explain_failures_without_secrets(api, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "smtp_password", "synthetic-secret-never-echo")
    broker, storage = Mock(), Mock()
    broker.ping.side_effect = OSError("synthetic-secret-never-echo")
    storage.head_bucket.side_effect = OSError("synthetic-secret-never-echo")
    with api[2]() as db:
        result = diagnose(db, broker, storage, "synthetic-bucket")
    assert result["status"] == "not_ready"
    assert result["checks"]["email_configuration"] == "unavailable"
    assert result["checks"]["redis"] == "unavailable"
    assert result["checks"]["storage"] == "unavailable"
    assert "synthetic-secret-never-echo" not in json.dumps(result)
    assert "docs/EMAIL_SIGN_IN.md" in json.dumps(result)


def test_diagnostics_refuse_owner_role_as_api_role(api, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.fixture.invalid")
    monkeypatch.setattr(settings, "smtp_from_email", "sender@example.com")
    with api[1]() as db:
        result = diagnose(db, Mock(), Mock(), "synthetic-bucket")
    assert result["checks"]["restricted_database_role"] == "unavailable"
    assert result["status"] == "not_ready"

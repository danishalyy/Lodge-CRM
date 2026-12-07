"""Read-only local diagnostics. Reports check names and safe guidance, never settings."""

import json
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text


def diagnose(db, broker, storage, bucket):
    from ..email_service import validate_email_configuration, _cipher

    checks = {}
    try:
        validate_email_configuration()
        _cipher()
        checks["email_configuration"] = "ok"
    except Exception:
        checks["email_configuration"] = "unavailable"
    try:
        with db.begin_nested():
            db.execute(text("SELECT 1"))
            checks["database"] = "ok"
            role = db.execute(
                text(
                    "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
                )
            ).one()
            checks["restricted_database_role"] = (
                "ok" if not any(role) else "unavailable"
            )
            config = Config()
            config.set_main_option(
                "script_location", str(Path(__file__).resolve().parents[2] / "alembic")
            )
            expected = set(ScriptDirectory.from_config(config).get_heads())
            actual = set(db.scalars(text("SELECT version_num FROM alembic_version")))
            checks["database_migrations"] = (
                "ok" if actual == expected else "unavailable"
            )
    except Exception:
        checks.setdefault("database", "unavailable")
        checks.setdefault("restricted_database_role", "unavailable")
        checks.setdefault("database_migrations", "unavailable")
    try:
        broker.ping()
        checks["redis"] = "ok"
        checks["worker_scheduler"] = (
            "ok" if broker.get("safarios:worker-heartbeat") else "unavailable"
        )
    except Exception:
        checks["redis"] = checks["worker_scheduler"] = "unavailable"
    try:
        storage.head_bucket(Bucket=bucket)
        checks["storage"] = "ok"
    except Exception:
        checks["storage"] = "unavailable"
    guidance = {
        "email_configuration": "Configure SMTP and a valid email/MFA encryption key in infra/.env. See docs/EMAIL_SIGN_IN.md. Restart api, worker and beat after changing settings.",
        "database": "Check database health and the application database URL. Preserve existing credentials and volumes.",
        "restricted_database_role": "Use APP_DATABASE_URL with the restricted application role; do not use the owner role for API requests.",
        "database_migrations": "Check the migrate service logs and run the existing Alembic upgrade path. Never delete the database to repair migrations.",
        "redis": "Check Redis health and connectivity from the API container.",
        "worker_scheduler": "Start worker and beat; allow up to 60 seconds for the scheduled heartbeat, then rerun diagnostics.",
        "storage": "Check minio and minio-init health, bucket permissions and the internal storage endpoint.",
    }
    return {
        "status": "ready" if all(v == "ok" for v in checks.values()) else "not_ready",
        "checks": checks,
        "next_steps": [guidance[k] for k, v in checks.items() if v != "ok"],
    }


def main():
    import boto3
    import redis
    from botocore.config import Config as BotoConfig
    from ..config import settings
    from ..db import SessionLocal

    broker = redis.Redis.from_url(
        settings.redis_url, socket_connect_timeout=3, socket_timeout=3
    )
    storage = boto3.client(
        "s3",
        endpoint_url=settings.object_storage_endpoint,
        aws_access_key_id=settings.object_storage_access_key,
        aws_secret_access_key=settings.object_storage_secret_key,
        region_name=settings.object_storage_region,
        config=BotoConfig(
            connect_timeout=3, read_timeout=3, retries={"max_attempts": 0}
        ),
    )
    try:
        with SessionLocal() as db:
            result = diagnose(db, broker, storage, settings.object_storage_bucket)
        print(json.dumps(result, indent=2))
    finally:
        broker.close()
        storage.close()
    raise SystemExit(0 if result["status"] == "ready" else 1)


if __name__ == "__main__":
    main()

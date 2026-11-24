"""Regressions for the November security checklist; no customer data or live delivery."""

import base64, hashlib, io, json, time
from datetime import datetime, timezone
from uuid import uuid4
from types import SimpleNamespace
import pytest, redis
from fastapi import HTTPException
from botocore.exceptions import ClientError
from PIL import Image
from pypdf import PdfWriter
from sqlalchemy import select
from app.services import abuse, media
from app.models import (
    LodgeEntitlementOverride,
    WildlifeSighting,
    WildlifeMedia,
    Task,
    TaskAttachment,
)


def image_bytes(kind="PNG"):
    if kind == "HEIF":
        import pillow_heif

        pillow_heif.register_heif_opener()
    out = io.BytesIO()
    Image.new("RGB", (12, 12), (40, 50, 60)).save(out, format=kind)
    return out.getvalue()


def pdf_bytes(active=False):
    out = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    if active:
        from pypdf.generic import NameObject, DictionaryObject, TextStringObject

        writer._root_object[NameObject("/OpenAction")] = DictionaryObject(
            {
                NameObject("/S"): NameObject("/JavaScript"),
                NameObject("/JS"): TextStringObject('app.alert("refused")'),
            }
        )
    writer.write(out)
    return out.getvalue()


class Store:
    def __init__(self):
        self.objects = {}
        self.signed = []
        self.writes = 0

    def generate_presigned_url(self, operation, **kwargs):
        self.signed.append((operation, kwargs))
        return "https://storage.invalid/" + kwargs["Params"]["Key"]

    def head_object(self, **kw):
        if kw["Key"] not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "HeadObject")
        row = self.objects[kw["Key"]]
        return {
            "ContentLength": len(row["Body"]),
            "ContentType": row["ContentType"],
            "Metadata": row.get("Metadata", {}),
        }

    def get_object(self, **kw):
        return {"Body": io.BytesIO(self.objects[kw["Key"]]["Body"])}

    def put_object(self, **kw):
        assert kw["IfNoneMatch"] == "*"
        if kw["Key"] in self.objects:
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        self.writes += 1
        self.objects[kw["Key"]] = kw
        return {"ETag": "synthetic"}


@pytest.fixture
def upload(account, monkeypatch):
    from app import main

    a = account
    store = Store()
    monkeypatch.setattr(main, "s3_internal", store)
    monkeypatch.setattr(main, "s3_public", store)
    with a["owner"]() as db:
        for f in ["wildlife", "task_attachments"]:
            db.add(
                LodgeEntitlementOverride(
                    lodge_id=a["lodge"].id,
                    feature_key=f,
                    enabled=True,
                    reason="Security regression",
                )
            )
        sighting = WildlifeSighting(
            lodge_id=a["lodge"].id,
            client_ref=uuid4(),
            species="Impala",
            observed_at=datetime.now(timezone.utc),
            reported_by_user_id=a["user"].id,
        )
        task = Task(
            lodge_id=a["lodge"].id, title="Photo proof", created_by_user_id=a["user"].id
        )
        db.add_all([sighting, task])
        db.commit()
    return {**a, "store": store, "sighting": sighting, "task": task}


@pytest.mark.parametrize(
    "kind,mime",
    [
        ("PNG", "image/png"),
        ("JPEG", "image/jpeg"),
        ("WEBP", "image/webp"),
        ("HEIF", "image/heic"),
        ("HEIF", "image/heif"),
    ],
)
def test_supported_images_decode_in_isolated_worker(kind, mime):
    media.validate_bytes(image_bytes(kind), mime)


def test_passive_pdf_accepted_but_active_pdf_refused():
    media.validate_bytes(pdf_bytes(), "application/pdf")
    with pytest.raises(HTTPException) as exc:
        media.validate_bytes(pdf_bytes(True), "application/pdf")
    assert exc.value.status_code == 422


@pytest.mark.parametrize(
    "raw,mime",
    [
        (b"not a png", "image/png"),
        (b'<svg onload="alert(1)"></svg>', "image/png"),
        (b"%PDF-not a PDF", "application/pdf"),
        (image_bytes("JPEG"), "image/png"),
    ],
)
def test_fake_or_mismatched_formats_fail_closed(raw, mime):
    with pytest.raises(HTTPException) as exc:
        media.validate_bytes(raw, mime)
    assert exc.value.status_code == 422


def prepare(a, kind, raw):
    mime = "image/png"
    body = {
        "content_type": mime,
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    base = f"/api/v1/lodges/{a['lodge'].id}/" + (
        "wildlife/media" if kind == "wildlife" else f"tasks/{a['task'].id}/attachments"
    )
    if kind == "tasks":
        body["file_name"] = "proof.png"
    response = a["client"].post(base + "/upload-url", json=body, headers=a["csrf"])
    assert response.status_code == 200, response.text
    key = response.json()["object_key"]
    a["store"].objects[key] = {"Body": raw, "ContentType": mime}
    if kind == "wildlife":
        body["sighting_id"] = str(a["sighting"].id)
    return base, {**body, "object_key": key}, response.json()


@pytest.mark.parametrize("kind", ["wildlife", "tasks"])
def test_presign_binds_exact_size_checksum_and_create_only(upload, kind):
    a = upload
    raw = image_bytes()
    _, body, reply = prepare(a, kind, raw)
    params = a["store"].signed[-1][1]["Params"]
    assert params["ContentLength"] == len(raw) and params["IfNoneMatch"] == "*"
    assert (
        params["ChecksumSHA256"]
        == base64.b64encode(hashlib.sha256(raw).digest()).decode()
    )
    assert (
        reply["required_headers"]["If-None-Match"] == "*"
        and reply["required_headers"]["x-amz-checksum-sha256"]
        == params["ChecksumSHA256"]
    )


@pytest.mark.parametrize("kind", ["wildlife", "tasks"])
def test_registration_rejects_fake_image_without_creating_media(upload, kind):
    a = upload
    base, body, _ = prepare(a, kind, b"harmless, not an image")
    result = a["client"].post(base, json=body, headers=a["csrf"])
    assert result.status_code == 422, result.text
    with a["owner"]() as db:
        model = WildlifeMedia if kind == "wildlife" else TaskAttachment
        assert not db.scalar(select(model.id).where(model.lodge_id == a["lodge"].id))
    assert a["store"].writes == 0


@pytest.mark.parametrize("kind", ["wildlife", "tasks"])
def test_download_uses_immutable_verified_copy_not_replaceable_staging(upload, kind):
    a = upload
    raw = image_bytes()
    base, body, _ = prepare(a, kind, raw)
    result = a["client"].post(base, json=body, headers=a["csrf"])
    assert result.status_code == 200, result.text
    assert a["store"].writes == 1
    a["store"].objects[body["object_key"]]["Body"] = b"replaced staging bytes"
    path = base + "/" + result.json()["id"] + "/download-url"
    result = a["client"].get(path)
    assert result.status_code == 200, result.text
    key = a["store"].signed[-1][1]["Params"]["Key"]
    assert (
        "/verified/" in key
        and key != body["object_key"]
        and a["store"].objects[key]["Body"] == raw
    )
    assert a["client"].get(path).status_code == 200 and a["store"].writes == 1


def test_legacy_invalid_media_cannot_get_new_download_capability(upload):
    a = upload
    raw = b"old invalid image"
    key = f"lodges/{a['lodge'].id}/wildlife/legacy.png"
    a["store"].objects[key] = {"Body": raw, "ContentType": "image/png"}
    with a["owner"]() as db:
        row = WildlifeMedia(
            lodge_id=a["lodge"].id,
            sighting_id=a["sighting"].id,
            object_key=key,
            content_type="image/png",
            size_bytes=len(raw),
            sha256=hashlib.sha256(raw).hexdigest(),
            uploaded_by_user_id=a["user"].id,
        )
        db.add(row)
        db.commit()
    response = a["client"].get(
        f"/api/v1/lodges/{a['lodge'].id}/wildlife/media/{row.id}/download-url"
    )
    assert response.status_code == 422, response.text
    assert not a["store"].signed


def test_rotating_login_identifiers_cannot_bypass_ip_budget(api, monkeypatch):
    from app import main

    monkeypatch.setattr(main.settings, "auth_ip_requests_per_window", 3)
    req = SimpleNamespace(client=SimpleNamespace(host="192.0.2.80"))
    for i in range(3):
        main.rate_limit_login(req, f"rotating-{i}@example.com")
    main.clear_login_limit(req, "rotating-0@example.com")
    with pytest.raises(HTTPException) as exc:
        main.rate_limit_login(req, "rotating-again@example.com")
    assert exc.value.status_code == 429


def test_aggregate_auth_budgets_hold_during_redis_outage(api, monkeypatch):
    from app import main
    from app.services.login_limits import LocalLoginLimits

    monkeypatch.setattr(main.settings, "auth_ip_requests_per_window", 3)

    def fail(*a, **kw):
        raise redis.ConnectionError()

    monkeypatch.setattr(main.redis_client, "eval", fail)
    monkeypatch.setattr(main.redis_client, "incr", fail)
    monkeypatch.setattr(main, "fallback_login_limits", LocalLoginLimits())
    req = SimpleNamespace(client=SimpleNamespace(host="192.0.2.81"))
    for i in range(3):
        main.rate_limit_login(req, f"offline-{i}@example.com")
    with pytest.raises(HTTPException) as exc:
        main.rate_limit_login(req, "offline-next@example.com")
    assert exc.value.status_code == 429


@pytest.mark.parametrize("streamed", [False, True])
def test_large_json_is_rejected_before_validation(api, streamed):
    client, _, _ = api
    raw = json.dumps(
        {"email": "large@example.com", "password": "x" * (1024 * 1024)}
    ).encode()
    response = client.post(
        "/api/v1/auth/login",
        content=iter([raw[:500_000], raw[500_000:]]) if streamed else raw,
        headers={"Content-Type": "application/json", "Origin": "http://localhost:3000"},
    )
    assert response.status_code == 413, response.text[:200]
    assert len(response.content) < 300
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_slow_json_body_is_bounded(api, monkeypatch):
    from app.services import request_limits

    monkeypatch.setattr(request_limits, "BODY_TIMEOUT_SECONDS", 0.001)

    def body():
        yield b"{"
        time.sleep(0.02)
        yield b'"email":"slow@example.com"}'

    result = api[0].post(
        "/api/v1/auth/login",
        content=body(),
        headers={"Content-Type": "application/json"},
    )
    assert result.status_code == 408, result.text[:200]


def test_forged_session_cookies_do_not_bypass_shared_ip_budget(api, monkeypatch):
    from app import main

    monkeypatch.setattr(main.settings, "api_ip_requests_per_minute", 3)
    for i in range(3):
        assert (
            api[0]
            .get("/api/v1/auth/me", headers={"Cookie": f"lodge_session=fake-{i}"})
            .status_code
            == 401
        )
    assert (
        api[0]
        .get("/api/v1/auth/me", headers={"Cookie": "lodge_session=different-fake"})
        .status_code
        == 429
    )


def test_sse_lease_caps_user_and_lodge_and_releases(api, monkeypatch):
    from app import main

    monkeypatch.setattr(main.settings, "sse_user_connections", 1)
    monkeypatch.setattr(main.settings, "sse_lodge_connections", 2)
    first = abuse.StreamLease("one", "lodge")
    second = abuse.StreamLease("two", "lodge")
    try:
        for user, lodge in [("one", "different-lodge"), ("three", "lodge")]:
            with pytest.raises(HTTPException) as exc:
                abuse.StreamLease(user, lodge)
            assert exc.value.status_code == 429
    finally:
        first.close()
        second.close()
    replacement = abuse.StreamLease("one", "lodge")
    replacement.close()
    replacement.close()


def test_sse_fails_closed_if_admission_is_unavailable(api, monkeypatch):
    def fail(*args, **kwargs):
        raise redis.ConnectionError()

    monkeypatch.setattr(redis.Redis, "eval", fail)
    with pytest.raises(HTTPException) as exc:
        abuse.StreamLease("one", "lodge")
    assert exc.value.status_code == 503


def test_audit_covers_every_registered_operation(api):
    from app.main import app
    from fastapi.routing import APIRoute
    from pathlib import Path
    import importlib.util

    root = Path(__file__).resolve().parents[4]
    spec = importlib.util.spec_from_file_location(
        "complete_audit", root / "scripts/qa_full_audit.py"
    )
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    rows, errors = audit.discover_routes(root / "apps/api/app")
    assert not errors and not audit.guard_issues(rows)
    actual = set()

    def walk(routes):
        for route in routes:
            if hasattr(route, "original_router"):
                walk(route.original_router.routes)
            elif isinstance(route, APIRoute):
                actual.update((method, route.path) for method in route.methods)

    walk(app.routes)
    assert actual == {(row[0], row[1]) for row in rows}


def test_attachment_registration_acknowledgement_can_be_retried(upload):
    a = upload
    base, body, _ = prepare(a, "tasks", image_bytes())
    first = a["client"].post(base, json=body, headers=a["csrf"])
    second = a["client"].post(base, json=body, headers=a["csrf"])
    assert (
        first.status_code == second.status_code == 200 and first.json() == second.json()
    )
    assert a["store"].writes == 1
    assert (
        a["client"]
        .post(base, json={**body, "file_name": "changed.png"}, headers=a["csrf"])
        .status_code
        == 409
    )


def test_media_parser_admission_is_bounded_and_released(api):
    lease = abuse.MediaLease()
    try:
        with pytest.raises(HTTPException) as exc:
            abuse.MediaLease()
        assert exc.value.status_code == 429
    finally:
        lease.close()
    replacement = abuse.MediaLease()
    replacement.close()


def test_orphan_cleanup_keeps_registered_fresh_and_unrelated_objects(upload):
    from app.services.media_cleanup import prune_staging
    from datetime import timedelta

    a = upload
    raw = image_bytes()
    base, body, _ = prepare(a, "wildlife", raw)
    registered = a["client"].post(base, json=body, headers=a["csrf"])
    assert registered.status_code == 200, registered.text
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    fresh = datetime.now(timezone.utc)
    orphan = f"lodges/{a['lodge'].id}/wildlife/{uuid4()}.png"
    active = f"lodges/{a['lodge'].id}/wildlife/{uuid4()}.png"
    unrelated = f"lodges/{a['lodge'].id}/knowledge/do-not-delete.pdf"
    for name in [orphan, active, unrelated]:
        a["store"].objects[name] = {"Body": raw, "ContentType": "image/png"}

    def listed(**kw):
        assert kw["MaxKeys"] <= 100
        return {
            "Contents": [
                {"Key": k, "LastModified": fresh if k == active else old}
                for k in list(a["store"].objects)
            ]
        }

    a["store"].list_objects_v2 = listed
    a["store"].delete_object = lambda **kw: a["store"].objects.pop(kw["Key"], None)
    result = prune_staging(a["application"], a["store"], "synthetic")
    assert result["removed"] == 1 and orphan not in a["store"].objects
    assert all(k in a["store"].objects for k in [body["object_key"], active, unrelated])
    assert any("/verified/" in k for k in a["store"].objects)


def test_body_deadline_does_not_end_live_response_after_body_is_complete(
    account, monkeypatch
):
    from app import live_events as live
    from app.services import request_limits

    monkeypatch.setattr(request_limits, "BODY_TIMEOUT_SECONDS", 0.001)
    monkeypatch.setattr(live, "MAX_STREAM_SECONDS", 0.05)
    monkeypatch.setattr(live, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(live, "HEARTBEAT_SECONDS", 0.01)
    response = account["client"].get(f"/api/v1/lodges/{account['lodge'].id}/events")
    assert response.status_code == 200 and "event: heartbeat" in response.text

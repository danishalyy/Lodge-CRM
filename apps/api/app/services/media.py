"""Signed, size/checksum-bound staging writes and server-only immutable verified objects."""

import base64, hashlib, json, subprocess, sys
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from botocore.exceptions import BotoCoreError, ClientError
from ..config import settings
from .abuse import budget, MediaLease

MAX_BYTES = 25_000_000


def signed_upload(signer, bucket, key, body):
    checksum = base64.b64encode(bytes.fromhex(body.sha256)).decode()
    params = {
        "Bucket": bucket,
        "Key": key,
        "ContentType": body.content_type,
        "ContentLength": body.size_bytes,
        "ChecksumSHA256": checksum,
        "IfNoneMatch": "*",
        "Metadata": {"sha256": body.sha256.lower()},
    }
    url = signer.generate_presigned_url(
        "put_object", Params=params, ExpiresIn=900, HttpMethod="PUT"
    )
    return {
        "object_key": key,
        "upload_url": url,
        "expires_in_seconds": 900,
        "required_headers": {
            "Content-Type": body.content_type,
            "x-amz-meta-sha256": body.sha256.lower(),
            "x-amz-checksum-sha256": checksum,
            "If-None-Match": "*",
        },
    }


def upload_budget(client, user_id, lodge_id):
    budget(
        client, "media-user:" + str(user_id), settings.media_user_uploads_per_hour, 3600
    )
    budget(
        client,
        "media-lodge:" + str(lodge_id),
        settings.media_lodge_uploads_per_hour,
        3600,
    )
    budget(client, "media-global", settings.media_global_uploads_per_hour, 3600)


def validate_bytes(data, mime):
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "Choose a file up to 25 MB")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "app.services.media_worker", mime],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        if result.returncode or result.stdout != b'{"verified":true}':
            raise ValueError()
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise HTTPException(
            422,
            "Choose a valid still image or a passive PDF. Invalid, active or oversized content is refused.",
        ) from None


def ensure_verified(store, bucket, source_key, mime, size, sha, lodge_id, kind):
    """Legacy objects are verified lazily. Staging PUT capabilities never target this key."""
    if not 0 < size <= MAX_BYTES:
        raise HTTPException(413, "Choose a file up to 25 MB")
    sha = sha.lower()
    source_id = hashlib.sha256(source_key.encode()).hexdigest()
    suffix = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
        "image/heic": "heic",
        "image/heif": "heif",
        "application/pdf": "pdf",
    }.get(mime)
    if not suffix:
        raise HTTPException(422, "Unsupported file type")
    verified = f"lodges/{lodge_id}/verified/{kind}/{source_id}/{sha}.{suffix}"
    metadata = {"sha256": sha, "safarios-verified": "v1", "source-key-hash": source_id}

    def valid(head):
        return (
            head.get("ContentLength") == size
            and head.get("ContentType") == mime
            and all(head.get("Metadata", {}).get(k) == v for k, v in metadata.items())
        )

    try:
        try:
            existing = store.head_object(Bucket=bucket, Key=verified)
            if valid(existing):
                return verified
            raise HTTPException(
                409, "Verified media metadata changed; contact the lodge administrator"
            )
        except ClientError as error:
            if str(error.response.get("Error", {}).get("Code")) not in {
                "404",
                "NoSuchKey",
                "NotFound",
            }:
                raise
        with MediaLease():
            head = store.head_object(Bucket=bucket, Key=source_key)
            if head.get("ContentLength") != size or head.get("ContentType") != mime:
                raise HTTPException(409, "Uploaded file metadata does not match")
            stream = store.get_object(Bucket=bucket, Key=source_key)["Body"]
            try:
                data = stream.read(MAX_BYTES + 1)
            finally:
                stream.close()
            if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
                raise HTTPException(
                    409, "Uploaded file size or checksum does not match"
                )
            validate_bytes(data, mime)
            try:
                store.put_object(
                    Bucket=bucket,
                    Key=verified,
                    Body=data,
                    ContentType=mime,
                    ContentLength=size,
                    ChecksumSHA256=base64.b64encode(bytes.fromhex(sha)).decode(),
                    Metadata=metadata,
                    IfNoneMatch="*",
                )
            except ClientError as error:
                if str(error.response.get("Error", {}).get("Code")) not in {
                    "PreconditionFailed",
                    "412",
                    "ConditionalRequestConflict",
                    "409",
                }:
                    raise
                if not valid(store.head_object(Bucket=bucket, Key=verified)):
                    raise HTTPException(
                        409, "Verified media changed; upload a new file"
                    )
        return verified
    except ClientError as error:
        if str(error.response.get("Error", {}).get("Code")) in {
            "404",
            "NoSuchKey",
            "NotFound",
        }:
            raise HTTPException(
                409, "The upload is unavailable or expired. Upload the file again."
            ) from None
        raise HTTPException(
            503, "Private media verification is temporarily unavailable"
        ) from None
    except (BotoCoreError, OSError):
        raise HTTPException(
            503, "Private media verification is temporarily unavailable"
        ) from None

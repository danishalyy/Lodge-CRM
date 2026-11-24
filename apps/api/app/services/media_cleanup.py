"""Remove only expired, unregistered server-issued staging keys, under registration locks."""

import hashlib, re, uuid
from datetime import datetime, timedelta, timezone
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from ..db import set_rls_context
from ..models import WildlifeMedia, TaskAttachment
from .state import lock_resources

PATTERN = re.compile(
    r"^lodges/([a-fA-F0-9-]{36})/(?:wildlife|tasks/[a-fA-F0-9-]{36})/([a-fA-F0-9-]{36})\.(jpg|png|webp|heic|heif|pdf)$"
)


def prune_staging(factory, store, bucket, cursor=None):
    now = datetime.now(timezone.utc)
    removed = 0
    try:
        page = store.list_objects_v2(
            Bucket=bucket,
            Prefix="lodges/",
            MaxKeys=100,
            **({"ContinuationToken": cursor} if cursor else {}),
        )
        for obj in page.get("Contents", []):
            source = obj["Key"]
            match = PATTERN.fullmatch(source)
            if not match or obj["LastModified"] > now - timedelta(hours=2):
                continue
            try:
                lodge = str(uuid.UUID(match[1]))
                uuid.UUID(match[2])
            except ValueError:
                continue
            with factory() as db:
                set_rls_context(db, None, True)
                db.execute(text("SET LOCAL lock_timeout = '2s'"))
                try:
                    lock_resources(
                        db,
                        lodge,
                        ("media_upload", uuid.uuid5(uuid.NAMESPACE_URL, source)),
                    )
                except OperationalError:
                    db.rollback()
                    continue
                if db.scalar(
                    select(WildlifeMedia.id).where(WildlifeMedia.object_key == source)
                ) or db.scalar(
                    select(TaskAttachment.id).where(TaskAttachment.object_key == source)
                ):
                    continue
                head = store.head_object(Bucket=bucket, Key=source)
                sha = head.get("Metadata", {}).get("sha256", "")
                if re.fullmatch(r"[a-f0-9]{64}", sha):
                    source_hash = hashlib.sha256(source.encode()).hexdigest()
                    kind = "wildlife" if "/wildlife/" in source else "tasks"
                    verified = (
                        f"lodges/{lodge}/verified/{kind}/{source_hash}/{sha}.{match[3]}"
                    )
                    try:
                        meta = store.head_object(Bucket=bucket, Key=verified).get(
                            "Metadata", {}
                        )
                        if (
                            meta.get("safarios-verified") == "v1"
                            and meta.get("source-key-hash") == source_hash
                            and meta.get("sha256") == sha
                        ):
                            store.delete_object(Bucket=bucket, Key=verified)
                    except ClientError as error:
                        if str(error.response.get("Error", {}).get("Code")) not in {
                            "NoSuchKey",
                            "404",
                            "NotFound",
                        }:
                            raise
                store.delete_object(Bucket=bucket, Key=source)
                removed += 1
        return {"removed": removed, "cursor": page.get("NextContinuationToken")}
    except (BotoCoreError, ClientError, OSError):
        return {"removed": removed, "cursor": cursor, "unavailable": True}

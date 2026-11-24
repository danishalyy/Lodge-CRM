"""Stream private object storage backups without extracting paths to disk."""

import argparse
import json
import re
import sys
import tarfile
from pathlib import PurePosixPath


def safe_key(name):
    path = PurePosixPath(name)
    if (
        not name
        or path.is_absolute()
        or "\\" in name
        or any(x in {"", ".", ".."} for x in name.split("/"))
    ):
        raise ValueError("Unsafe object key in backup")
    return name


def object_headers(entry):
    content_type = entry.pax_headers.get(
        "safarios.content-type", "application/octet-stream"
    )
    raw = entry.pax_headers.get("safarios.metadata", "{}")
    if (
        len(content_type) > 255
        or re.search(r"[\x00-\x1f\x7f]", content_type)
        or len(raw.encode()) > 8192
    ):
        raise ValueError("Invalid object metadata")
    try:
        metadata = json.loads(raw)
    except (ValueError, TypeError):
        raise ValueError("Invalid object metadata") from None
    if not isinstance(metadata, dict) or any(
        not isinstance(k, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", k)
        or not isinstance(v, str)
        or len(v) > 2048
        or re.search(r"[\x00-\x1f\x7f]", v)
        for k, v in metadata.items()
    ):
        raise ValueError("Invalid object metadata")
    return {"ContentType": content_type, **({"Metadata": metadata} if metadata else {})}


def export_objects(client, bucket, output):
    count = 0
    with tarfile.open(fileobj=output, mode="w|") as archive:
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for item in page.get("Contents", []):
                key = safe_key(item["Key"])
                response = client.get_object(Bucket=bucket, Key=key)
                try:
                    entry = tarfile.TarInfo(key)
                    entry.size = response["ContentLength"]
                    entry.mode = 0o600
                    entry.pax_headers = {
                        "safarios.content-type": response.get(
                            "ContentType", "application/octet-stream"
                        ),
                        "safarios.metadata": json.dumps(
                            response.get("Metadata", {}),
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    }
                    object_headers(entry)
                    archive.addfile(entry, response["Body"])
                finally:
                    response["Body"].close()
                count += 1
    return count


def validate_archive(stream):
    seen = set()
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for entry in archive:
            key = safe_key(entry.name)
            if not entry.isfile() or key in seen:
                raise ValueError("Duplicate or non-regular object in backup")
            seen.add(key)
            object_headers(entry)
            body = archive.extractfile(entry)
            remaining = entry.size
            while remaining:
                part = body.read(min(1024 * 1024, remaining))
                if not part:
                    raise ValueError("Truncated object in backup")
                remaining -= len(part)
    return len(seen)


class Unseekable:
    def __init__(self, source):
        self.source = source

    def read(self, size=-1):
        return self.source.read(size)


def restore_objects(client, bucket, stream):
    # The operator wrapper authenticates the complete archive before this call.
    # The target bucket must be fresh; never overwrite customer objects.
    if client.list_objects_v2(Bucket=bucket, MaxKeys=1).get("Contents"):
        raise ValueError("Restore requires an empty target bucket")
    seen = set()
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for entry in archive:
            key = safe_key(entry.name)
            if not entry.isfile() or key in seen:
                raise ValueError("Duplicate or non-regular object in backup")
            seen.add(key)
            client.upload_fileobj(
                Unseekable(archive.extractfile(entry)),
                bucket,
                key,
                ExtraArgs=object_headers(entry),
            )
    return len(seen)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["export", "restore", "check-empty", "validate"]
    )
    args = parser.parse_args()
    if args.action == "validate":
        validate_archive(sys.stdin.buffer)
        return
    import boto3
    from ..config import settings

    client = boto3.client(
        "s3",
        endpoint_url=settings.object_storage_endpoint,
        aws_access_key_id=settings.object_storage_access_key,
        aws_secret_access_key=settings.object_storage_secret_key,
        region_name=settings.object_storage_region,
    )
    bucket = settings.object_storage_bucket
    if args.action == "export":
        export_objects(client, bucket, sys.stdout.buffer)
    elif args.action == "restore":
        restore_objects(client, bucket, sys.stdin.buffer)
    elif client.list_objects_v2(Bucket=bucket, MaxKeys=1).get("Contents"):
        raise ValueError("Restore requires an empty target bucket")


if __name__ == "__main__":
    main()

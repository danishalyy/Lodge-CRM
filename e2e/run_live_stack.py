"""Disposable local QA stack. Uses only a newly created database and captured mail."""

import os, sys, subprocess, threading, socketserver, json, time, tempfile, socket
from pathlib import Path
from datetime import date, timedelta, datetime, timezone
from uuid import uuid4
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(tempfile.mkdtemp(prefix="safarios-live-qa-"))
for name in [
    "TEST_DATABASE_ADMIN_URL",
    "REDIS_URL",
    "OBJECT_STORAGE_ENDPOINT",
    "OBJECT_STORAGE_ACCESS_KEY",
    "OBJECT_STORAGE_SECRET_KEY",
]:
    if not os.getenv(name):
        raise SystemExit(
            f"Set {name} for dedicated test services. Never use customer infrastructure for live QA."
        )
for port in [8107, 3109]:
    with socket.socket() as probe:
        # Allow an immediate rerun after teardown while old connections time out.
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))
        probe.listen()
print(f"Private test artifacts: {OUT}", flush=True)
for k in ["AWS_PROFILE", "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE"]:
    os.environ.pop(k, None)
os.environ.update(APP_ENV="development", AWS_EC2_METADATA_DISABLED="true")
sys.path.insert(0, str(ROOT / "apps/api/tests/integration"))
import conftest

gen = conftest.database.__wrapped__()
owner, application = next(gen)
children = []
mail = []


class SMTP(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 local QA mail\r\n")
        while line := self.rfile.readline():
            verb = line.decode(errors="replace").split()[0].upper()
            if verb == "DATA":
                self.wfile.write(b"354 Send message\r\n")
                chunks = []
                while (part := self.rfile.readline()) not in [b".\r\n", b""]:
                    chunks.append(part)
                from email import policy
                from email.parser import BytesParser

                message = BytesParser(policy=policy.default).parsebytes(
                    b"".join(chunks)
                )
                text = message.get_body(preferencelist=("plain",)).get_content()
                mail.append(
                    {"to": message["To"], "subject": message["Subject"], "body": text}
                )
                temp = OUT / "mailbox.next.json"
                temp.write_text(json.dumps(mail))
                temp.chmod(0o600)
                temp.replace(OUT / "mailbox.json")
                self.wfile.write(b"250 captured\r\n")
            elif verb == "EHLO":
                self.wfile.write(b"250-localhost\r\n250 SIZE 1000000\r\n")
            elif verb == "QUIT":
                self.wfile.write(b"221 bye\r\n")
                break
            else:
                self.wfile.write(b"250 OK\r\n")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


smtp = Server(("127.0.0.1", 0), SMTP)
threading.Thread(target=smtp.serve_forever, daemon=True).start()
os.environ.update(
    DATABASE_URL=application.kw["bind"].url.render_as_string(hide_password=False),
    MFA_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    COOKIE_SECURE="false",
    FRONTEND_ORIGINS="http://127.0.0.1:3109",
    PUBLIC_WEB_URL="http://127.0.0.1:3109",
    SMTP_HOST="127.0.0.1",
    SMTP_PORT=str(smtp.server_address[1]),
    SMTP_FROM_EMAIL="qa@example.com",
    SMTP_USE_TLS="false",
    SMTP_USE_SSL="false",
    SMTP_USERNAME="",
    SMTP_PASSWORD="",
)
os.environ["OBJECT_STORAGE_BUCKET"] = "safarios-live-qa-" + uuid4().hex
os.environ["OBJECT_STORAGE_PUBLIC_ENDPOINT"] = os.environ["OBJECT_STORAGE_ENDPOINT"]
os.environ["MEDIA_PUBLIC_ORIGIN"] = os.environ["OBJECT_STORAGE_ENDPOINT"]
from urllib.parse import urlsplit

storage_host = urlsplit(os.environ["OBJECT_STORAGE_ENDPOINT"]).hostname
no_proxy = os.environ.get("NO_PROXY", os.environ.get("no_proxy", "localhost,127.0.0.1"))
os.environ["NO_PROXY"] = os.environ["no_proxy"] = no_proxy + "," + storage_host
sys.path.insert(0, str(ROOT / "apps/api"))
from app.models import User, Lodge, Membership, Role, Subscription
from app.security import hash_password, encrypt_mfa_secret
import pyotp
from sqlalchemy import select
import secrets

password = secrets.token_urlsafe(24)
platform_secret = pyotp.random_base32()
with owner() as db:
    user = User(
        email="owner-" + uuid4().hex + "@example.com",
        full_name="QA Lodge Owner",
        password_hash=hash_password(password),
    )
    lodge = Lodge(name="Disposable QA Lodge", timezone="Africa/Johannesburg")
    platform = User(
        email="platform-" + uuid4().hex + "@example.com",
        full_name="QA Platform Operator",
        password_hash=hash_password(password),
        is_super_admin=True,
        mfa_enabled_at=datetime.now(timezone.utc),
        mfa_secret_encrypted=encrypt_mfa_secret(platform_secret),
    )
    db.add_all([user, lodge, platform])
    db.flush()
    role = db.scalar(select(Role).where(Role.key == "lodge_admin"))
    db.add(Membership(user_id=user.id, lodge_id=lodge.id, role_id=role.id))
    db.add(
        Subscription(
            lodge_id=lodge.id,
            package="Premium",
            start_date=date.today() - timedelta(days=1),
            expiry_date=date.today() + timedelta(days=90),
        )
    )
    db.commit()
    config = {
        "email": user.email,
        "password": password,
        "lodge": str(lodge.id),
        "user": str(user.id),
        "base": "http://127.0.0.1:3109",
        "mailbox": str(OUT / "mailbox.json"),
        "disposable": True,
        "platform": {
            "email": platform.email,
            "password": password,
            "totpSecret": platform_secret,
        },
    }
from PIL import Image

photo = OUT / "synthetic-photo.png"
Image.new("RGB", (8, 8), (90, 80, 60)).save(photo, format="PNG")
config["photo"] = str(photo)
path = OUT / "runtime.json"
path.write_text(json.dumps(config))
path.chmod(0o600)


def start(name, args, cwd):
    f = open(OUT / (name + ".log"), "w")
    children.append(
        subprocess.Popen(
            args, cwd=cwd, stdout=f, stderr=subprocess.STDOUT, env=dict(os.environ)
        )
    )


store = None
storage_created = False
try:
    import boto3
    from botocore.config import Config as BotoConfig

    store = boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_STORAGE_ENDPOINT"],
        aws_access_key_id=os.environ["OBJECT_STORAGE_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_STORAGE_SECRET_KEY"],
        region_name="us-east-1",
        config=BotoConfig(
            connect_timeout=5, read_timeout=5, retries={"max_attempts": 0}
        ),
    )
    store.create_bucket(Bucket=os.environ["OBJECT_STORAGE_BUCKET"])
    storage_created = True
    start(
        "api-runtime",
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8107",
        ],
        ROOT / "apps/api",
    )
    start(
        "worker-runtime",
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "app.celery_app.celery_app",
            "worker",
            "--include=app.worker",
            "--pool=solo",
            "--loglevel=WARNING",
        ],
        ROOT / "apps/api",
    )
    start(
        "beat-runtime",
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "app.celery_app.celery_app",
            "beat",
            "--loglevel=WARNING",
            "--schedule",
            str(OUT / "beat-schedule"),
        ],
        ROOT / "apps/api",
    )
    import httpx

    for _ in range(100):
        try:
            if httpx.get("http://127.0.0.1:8107/health").status_code == 200:
                break
        except Exception:
            pass
        time.sleep(0.2)
    else:
        raise RuntimeError("API not ready; inspect private log")
    (OUT / "runtime-ready").write_text("ready")
    print(
        "Isolated API, restricted database, SMTP capture, worker and scheduler running.",
        flush=True,
    )
    with open(OUT / "build.log", "w") as log:
        built = subprocess.run(
            ["npm", "--prefix", str(ROOT / "apps/web"), "run", "build"],
            env=dict(os.environ, API_INTERNAL_URL="http://127.0.0.1:8107"),
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    if built.returncode:
        raise RuntimeError("Frontend build failed; inspect the private build log")
    with open(OUT / "browser.log", "w") as log:
        checked = subprocess.run(
            ["node", str(ROOT / "e2e/live-workflows.cjs")],
            env=dict(os.environ, SAFARIOS_QA_CONFIG=str(path)),
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    if checked.returncode:
        raise RuntimeError(
            "Live browser workflow checks failed; inspect the private browser log and live-results.json"
        )
    with open(OUT / "diagnostics.log", "w") as log:
        diagnosed = subprocess.run(
            [sys.executable, "-m", "app.ops.diagnose"],
            cwd=ROOT / "apps/api",
            stdout=log,
            stderr=subprocess.STDOUT,
            env=dict(os.environ),
        )
    if diagnosed.returncode:
        raise RuntimeError(
            "Running-stack diagnostics failed; inspect the private diagnostics log"
        )
    print(
        "Live workflow, SMTP, layout and bounded performance checks passed.", flush=True
    )
except KeyboardInterrupt:
    raise SystemExit(130)
finally:
    for child in reversed(children):
        child.terminate()
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    smtp.shutdown()
    smtp.server_close()
    try:
        if store and storage_created:
            bucket = os.environ["OBJECT_STORAGE_BUCKET"]
            for page in store.get_paginator("list_objects_v2").paginate(Bucket=bucket):
                for obj in page.get("Contents", []):
                    store.delete_object(Bucket=bucket, Key=obj["Key"])
            store.delete_bucket(Bucket=bucket)
    except Exception:
        print(
            "Disposable storage cleanup needs review; see the private artifact directory.",
            file=sys.stderr,
        )
    finally:
        if store:
            store.close()
    gen.close()
    path.unlink(missing_ok=True)
    (OUT / "mailbox.json").unlink(missing_ok=True)

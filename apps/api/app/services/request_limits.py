"""Streaming byte/time limits applied before JSON/multipart parsing, plus API budgets."""

import re
import anyio
import redis
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from fastapi import HTTPException
from ..config import settings
from .abuse import budget, client_ip, key


BODY_TIMEOUT_SECONDS = 30


class RequestLimits:
    def __init__(self, app):
        self.app = app
        self.redis = redis.Redis.from_url(
            settings.redis_url, socket_connect_timeout=1, socket_timeout=1
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        request = Request(scope)
        if scope["method"] != "OPTIONS":
            identity = request.cookies.get("lodge_session")
            try:
                await anyio.to_thread.run_sync(
                    lambda: budget(
                        self.redis,
                        "api-ip-total:" + key(client_ip(request)),
                        settings.api_ip_requests_per_minute,
                        60,
                    )
                )
                await anyio.to_thread.run_sync(
                    lambda: budget(
                        self.redis,
                        ("api-session:" if identity else "api-ip:")
                        + key(identity or client_ip(request)),
                        (
                            settings.api_session_requests_per_minute
                            if identity
                            else settings.api_anonymous_requests_per_minute
                        ),
                        60,
                    )
                )
            except HTTPException as exc:
                return await JSONResponse(
                    {"detail": exc.detail},
                    status_code=exc.status_code,
                    headers=exc.headers,
                )(scope, receive, send)
        maximum = (
            10 * 1024 * 1024 + 65536
            if re.fullmatch(r"/api/v1/lodges/[^/]+/ai/knowledge", scope["path"])
            else 1024 * 1024
        )
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            length = maximum + 1
        if length < 0 or length > maximum:
            return await JSONResponse(
                {"detail": "Request body is too large"}, status_code=413
            )(scope, receive, send)
        total = 0
        complete = (
            length == 0
            and not request.headers.get("transfer-encoding")
            and scope["method"] in {"GET", "HEAD", "OPTIONS"}
        )
        started = anyio.current_time()

        async def limited():
            nonlocal total, complete
            if complete:
                return await receive()
            remaining = BODY_TIMEOUT_SECONDS - (anyio.current_time() - started)
            if remaining <= 0:
                raise StarletteHTTPException(408, "Request body timed out")
            try:
                with anyio.fail_after(remaining):
                    message = await receive()
            except TimeoutError:
                raise StarletteHTTPException(408, "Request body timed out") from None
            if anyio.current_time() - started > BODY_TIMEOUT_SECONDS:
                raise StarletteHTTPException(408, "Request body timed out")
            complete = message.get("type") == "http.disconnect" or (
                message.get("type") == "http.request"
                and not message.get("more_body", False)
            )
            total += len(message.get("body", b""))
            if total > maximum:
                raise StarletteHTTPException(413, "Request body is too large")
            return message

        await self.app(scope, limited, send)

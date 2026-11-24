"""Bounded request budgets and leases; never trust client-supplied forwarding headers."""

import hashlib
import secrets
import time
import redis
from fastapi import HTTPException
from .login_limits import LocalLoginLimits
from ..config import settings

NAMESPACE = "safarios:limits:v1"
fallback = LocalLoginLimits()


def key(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def client_ip(request):
    return request.client.host if request.client else "unknown"


def budget(client, name, limit, window, local=None):
    name = NAMESPACE + ":" + name
    try:
        count = client.eval(
            "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",
            1,
            name,
            window,
        )
        allowed = count <= limit
    except redis.RedisError:
        allowed = (local or fallback).allow(name, limit, window)
    if not allowed:
        raise HTTPException(
            429,
            "Too many requests. Please try again later.",
            headers={"Retry-After": str(window)},
        )


def auth_budgets(client, local, request, email):
    ip = client_ip(request)
    subject = email.strip().lower()
    budget(
        client,
        "auth-ip:" + key(ip),
        settings.auth_ip_requests_per_window,
        settings.login_rate_window_seconds,
        local,
    )
    budget(
        client,
        "auth-subject:" + key(subject),
        settings.auth_subject_requests_per_window,
        settings.login_rate_window_seconds,
        local,
    )


LEASE = """
for i=1,#KEYS do
 redis.call('ZREMRANGEBYSCORE',KEYS[i],'-inf',ARGV[1])
 if redis.call('ZCARD',KEYS[i])>=tonumber(ARGV[3+i]) then return 0 end
end
for i=1,#KEYS do redis.call('ZADD',KEYS[i],ARGV[2],ARGV[3]);redis.call('EXPIRE',KEYS[i],tonumber(ARGV[2])-tonumber(ARGV[1])+5) end
return 1
"""


class ResourceLease:
    def __init__(self, keys, limits, ttl=180):
        self.client = redis.Redis.from_url(
            settings.redis_url, socket_connect_timeout=2, socket_timeout=2
        )
        self.keys = [NAMESPACE + ":" + value for value in keys]
        self.token = secrets.token_hex(16)
        now = int(time.time())
        try:
            ok = self.client.eval(
                LEASE, len(self.keys), *self.keys, now, now + ttl, self.token, *limits
            )
        except redis.RedisError:
            self.client.close()
            raise HTTPException(
                503, "Resource admission is temporarily unavailable"
            ) from None
        if not ok:
            self.client.close()
            raise HTTPException(
                429,
                "This service is busy. Please try again shortly",
                headers={"Retry-After": "30"},
            )
        self.closed = False

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            for name in self.keys:
                self.client.zrem(name, self.token)
        except redis.RedisError:
            pass
        finally:
            self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class StreamLease(ResourceLease):
    def __init__(self, user_id, lodge_id, ttl=330):
        super().__init__(
            ["stream-user:" + key(user_id), "stream-lodge:" + key(lodge_id)],
            [settings.sse_user_connections, settings.sse_lodge_connections],
            ttl,
        )


class MediaLease(ResourceLease):
    def __init__(self):
        super().__init__(
            ["media-verification-global"], [settings.media_validation_concurrency], 180
        )

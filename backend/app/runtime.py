"""Optional shared infrastructure. No credentials or request bodies in telemetry."""
import hashlib
import json
import logging
import math
import os
import threading
import time
from collections import OrderedDict, deque
from functools import lru_cache
from uuid import uuid4

from fastapi import HTTPException

log = logging.getLogger("uvicorn.error")
_lock = threading.Lock()
_windows = OrderedDict()
_latencies = deque(maxlen=1000)
_retry_at = 0.0
_tracer = None


@lru_cache
def redis_client():
    from redis import Redis
    return Redis.from_url(os.environ["REDIS_URL"], socket_connect_timeout=.4,
                          socket_timeout=.5, retry_on_timeout=False)


def optional_redis(action):
    global _retry_at
    if not os.getenv("REDIS_URL") or time.monotonic() < _retry_at:
        return None
    try:
        return action(redis_client())
    except Exception:
        _retry_at = time.monotonic() + 30
        log.warning('{"event":"redis_unavailable","retry_seconds":30}')
        return None


def catalogue(action, *args):
    def execute(client):
        prefix = "aidflow:catalogue:v1"
        if action == "invalidate":
            return client.incr(prefix)
        if action == "read":
            generation = client.get(prefix) or b"0"
            key = f"{prefix}:{int(generation)}:{args[0]}:{args[1]}"
            return key, client.get(key)
        return client.set(args[0], args[1], ex=60)
    return optional_redis(execute)


def _limited(identity, limit):
    minute = int(time.time()) // 60
    key = f"aidflow:limit:{minute}:" + hashlib.sha256(identity.encode()).hexdigest()
    count = optional_redis(lambda c: c.pipeline().incr(key).expire(key, 120).execute()[0])
    if count is None:
        with _lock:
            count = _windows[key] = _windows.get(key, 0) + 1
            if len(_windows) > 10000:
                _windows.popitem(last=False)
    return count > limit


def enforce_limit(identity, limit):
    if _limited(identity, limit):
        raise HTTPException(429, "Too many requests. Try again shortly.",
                            headers={"Retry-After": str(60 - int(time.time()) % 60)})


def start_tracing():
    global _tracer
    if _tracer or not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=4)))
    _tracer = provider.get_tracer("aidflow.api")


def latency():
    with _lock:
        samples = sorted(_latencies)
    return {"samples": len(samples), "p95_ms": samples[math.ceil(.95 * len(samples)) - 1] if samples else None}


class ApiTelemetry:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1/"):
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        request_id = uuid4().hex
        status = 500
        recorded = False
        span = _tracer.start_span("api") if _tracer else None

        def record():
            nonlocal recorded
            if recorded:
                return
            recorded = True
            ms = round((time.perf_counter() - started) * 1000, 2)
            # Included FastAPI routers keep only the relative path on scope["route"].
            context = scope.get("fastapi", {}).get("effective_route_context")
            route = (getattr(context, "path_format", None)
                     or getattr(scope.get("route"), "path", None) or "unknown")
            with _lock:
                _latencies.append(ms)
            if span:
                span.update_name(scope["method"] + " " + route)
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status)
                span.end()
            log.info(json.dumps(dict(event="api", request_id=request_id, method=scope["method"],
                                     route=route, status=status, duration_ms=ms)))

        async def emit(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).extend([
                    (b"x-request-id", request_id.encode()), (b"cache-control", b"private, no-store"),
                    (b"x-content-type-options", b"nosniff")])
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                record()
        try:
            await self.app(scope, receive, emit)
        finally:
            record()

"""Browser and request boundaries shared by FastAPI and the Railway SPA."""
import logging
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

log = logging.getLogger("uvicorn.error")


def origin(value):
    url = urlsplit(value)
    if (url.scheme not in {"https", "http"} or not url.hostname or url.username is not None
            or url.password is not None or url.path not in {"", "/"} or url.query or url.fragment
            or any(c.isspace() or c in "*;',\\" for c in value)):
        raise ValueError("Expected an explicit HTTP(S) origin")
    # Accessing port also rejects malformed and out-of-range port numbers.
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    port = url.port
    if port == 0:
        raise ValueError("Invalid origin port")
    if port and port != (443 if url.scheme == "https" else 80):
        host += f":{port}"
    return f"{url.scheme}://{host}"


class HttpSecurity:
    def __init__(self, app, origins, supabase_url, upload_mb):
        self.app = app
        self.origins = frozenset(origins)
        self.upload_bytes = upload_mb * 1024 * 1024 + 65536  # multipart framing
        connect = "'self'" + (" " + origin(supabase_url) if supabase_url else "")
        self.policy = (
            "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; "
            "form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src " + connect
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope["path"]
        api = path.startswith("/api/v1/")
        started = False

        async def secure_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                if scope["scheme"] == "https":
                    headers["Strict-Transport-Security"] = "max-age=31536000"
                if api:
                    headers["Cache-Control"] = "private, no-store"
                # FastAPI's interactive docs ship their own inline bootstrap.
                if path in {"/api/docs", "/api/redoc", "/docs/oauth2-redirect"}:
                    headers["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'none'"
                else:
                    headers["Content-Security-Policy"] = self.policy
            await send(message)

        async def reject(status, reason):
            response = JSONResponse({"detail": reason}, status_code=status)
            await response(scope, receive, secure_send)

        if api and scope["method"] not in {"GET", "HEAD", "OPTIONS"}:
            headers = Headers(scope=scope)
            origins = headers.getlist("origin")
            host = headers.get("host", "").lower()
            # A TLS-terminating proxy can present the same public host over HTTP.
            local = {f"{scope['scheme']}://{host}", f"https://{host}"}
            if origins and (len(origins) != 1 or origins[0] not in (self.origins | local)):
                log.warning('{"event":"origin_rejected","status":403}')
                return await reject(403, "Origin not allowed")
            limit = self.upload_bytes if path == "/api/v1/documents/upload" else 1024 * 1024
            try:
                length = int(headers.get("content-length", "0"))
                if length < 0:
                    raise ValueError
            except ValueError:
                return await reject(400, "Invalid request length")
            if length > limit:
                log.warning('{"event":"request_size_rejected","status":413}')
                return await reject(413, "Request body too large")

            remaining = limit

            async def limited_receive():
                nonlocal remaining
                message = await receive()
                remaining -= len(message.get("body", b""))
                if remaining < 0:
                    raise HTTPException(413, "Request body too large")
                return message
        else:
            limited_receive = receive

        try:
            await self.app(scope, limited_receive, secure_send)
        except Exception as exc:
            # Provider exceptions can contain URLs, request data and credentials.
            log.error('{"event":"request_failure","error_type":"%s"}', type(exc).__name__)
            if started:
                raise RuntimeError("Response interrupted") from None
            await reject(500, "Request could not be completed")

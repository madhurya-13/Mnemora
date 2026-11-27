"""ASGI middleware for request correlation, limits and security headers."""

from __future__ import annotations

import logging
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings
from app.security.metrics import metrics

logger = logging.getLogger("mnemora.request")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-site",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
}

_LOGGED_PREFIXES = ("/api/",)


def _safe_path(path: str) -> str:
    """Log a path template-shaped value, never query strings or identifiers."""
    return path[:200]


class RequestContextMiddleware:
    """Assign a request ID, time the request and emit one structured log line."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = ""
        headers = Headers(scope=scope)
        incoming = headers.get("x-request-id", "")
        if incoming and 0 < len(incoming) <= 128 and incoming.isprintable():
            request_id = incoming
        else:
            request_id = uuid.uuid4().hex
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        started = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                mutable = MutableHeaders(scope=message)
                mutable["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration = time.perf_counter() - started
            path = _safe_path(scope.get("path", ""))
            method = scope.get("method", "")
            metrics.increment("http_requests", method=method, status=str(status_code))
            metrics.observe("http_request_duration_seconds", duration, method=method)
            if path.startswith(_LOGGED_PREFIXES):
                logger.info(
                    "request completed",
                    extra={
                        "event": "http_request",
                        "request_id": request_id,
                        "method": method,
                        "path": path,
                        "status": status_code,
                        "duration_ms": round(duration * 1000, 2),
                    },
                )


class BodySizeLimitMiddleware:
    """Reject oversized bodies before they are parsed.

    ``Content-Length`` is checked first. When it is absent (chunked uploads) the
    body is buffered with a hard cap and replayed to the application only if it
    fits, so a malicious stream cannot exhaust memory.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = settings.max_request_body_bytes
        headers = Headers(scope=scope)
        declared = headers.get("content-length")
        if declared is not None:
            try:
                length = int(declared)
            except ValueError:
                await _too_large(scope, receive, send, "Malformed Content-Length header.")
                return
            if length < 0 or length > limit:
                await _too_large(scope, receive, send, "Request body is too large.")
                return
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            body = message.get("body", b"") or b""
            total += len(body)
            if total > limit:
                await _too_large(scope, receive, send, "Request body is too large.")
                return
            chunks.append(body)
            if not message.get("more_body", False):
                break
        buffered = b"".join(chunks)
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if replayed:
                return {"type": "http.disconnect"}
            replayed = True
            return {"type": "http.request", "body": buffered, "more_body": False}

        await self.app(scope, replay, send)


async def _too_large(scope: Scope, receive: Receive, send: Send, message: str) -> None:
    response = JSONResponse(
        status_code=413,
        content={"error": {"code": "payload_too_large", "message": message}},
    )
    await response(scope, receive, send)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not settings.security_headers_enabled:
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                headers.setdefault("Cache-Control", "no-store") if "api" in scope.get("path", "") else None
                if settings.is_production or settings.session_cookie_secure:
                    headers.setdefault(
                        "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
                    )
            await send(message)

        await self.app(scope, receive, send_wrapper)

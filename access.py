"""Shared-instance access control for the SpecMind HTTP API."""

import hmac
import os
import re
from ipaddress import ip_address

from starlette.responses import JSONResponse

PUBLIC_PATHS = {"/", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,256}")
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
MAX_REQUEST_BYTES = 64 * 1024


class LimitRequestBody:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > MAX_REQUEST_BYTES:
                response = JSONResponse({"detail": "Request exceeds the 64 KiB API body limit."},
                                        status_code=413, headers={"Cache-Control": "no-store"})
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body"):
                break

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            data = bytes(body)
            body = None
            return {"type": "http.request", "body": data, "more_body": False}

        await self.app(scope, replay, send)


def secure_transport(request):
    if request.url.scheme == "https":
        return True
    if (request.url.scheme != "http" or os.environ.get("SPECMIND_REQUIRE_HTTPS", "0") != "0"
            or request.url.hostname not in LOOPBACK_HOSTS or not request.client
            or any(name in request.headers for name in ("forwarded", "x-forwarded-for", "x-forwarded-proto"))):
        return False
    try:
        return ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def credentials():
    admin = os.environ.get("SPECMIND_ADMIN_TOKEN", "")
    viewer = os.environ.get("SPECMIND_VIEWER_TOKEN", "")
    if not TOKEN_PATTERN.fullmatch(admin) or (viewer and not TOKEN_PATTERN.fullmatch(viewer)):
        return None
    if viewer and hmac.compare_digest(admin, viewer):
        return None
    return admin, viewer


async def protect_api(request, call_next):
    headers = {"Cache-Control": "no-store"}
    if not secure_transport(request):
        return JSONResponse({"detail": "HTTPS is required. Use the HTTPS address to access SpecMind."},
                            status_code=403, headers=headers)
    path = request.url.path.rstrip("/") or "/"
    if path in PUBLIC_PATHS or path.startswith("/assets/"):
        response = await call_next(request)
        if path == "/" or path.startswith("/assets/"):
            frame_ancestors = os.environ.get("SPECMIND_FRAME_ANCESTORS", "'none'").strip() or "'none'"
            response.headers["Content-Security-Policy"] = (
                f"default-src 'self'; object-src 'none'; base-uri 'none'; "
                f"frame-ancestors {frame_ancestors}; form-action 'self'"
            )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    configured = credentials()
    if configured is None:
        return JSONResponse({"detail": "API access is locked. Configure valid SpecMind access tokens on the server."},
                            status_code=503, headers=headers)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    admin, viewer = configured
    role = None
    if scheme.casefold() == "bearer" and TOKEN_PATTERN.fullmatch(token):
        if hmac.compare_digest(token, admin):
            role = "admin"
        elif viewer and hmac.compare_digest(token, viewer):
            role = "viewer"
    if role is None:
        return JSONResponse({"detail": "Enter a valid SpecMind access token."}, status_code=401,
                            headers={**headers, "WWW-Authenticate": "Bearer"})
    if path == "/index" and request.method == "POST" and role != "admin":
        return JSONResponse({"detail": "An administrator token is required to rebuild the index."},
                            status_code=403, headers=headers)
    request.state.role = role
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from starlette.responses import JSONResponse
import requests

from access import LimitRequestBody, MAX_REQUEST_BYTES, protect_api
from cli import _get, access_headers

ADMIN = "a" * 43
VIEWER = "v" * 43


class AccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_body_limit_applies_to_streamed_requests_before_handler(self):
        for size, status in ((12, 200), (MAX_REQUEST_BYTES + 1, 413)):
            events = iter([
                {"type": "http.request", "body": b"x" * min(size, MAX_REQUEST_BYTES), "more_body": True},
                {"type": "http.request", "body": b"x" if size > MAX_REQUEST_BYTES else b"", "more_body": False},
            ])
            sent = []
            async def receive():
                return next(events)
            async def send(event):
                sent.append(event)
            async def endpoint(scope, receive, send):
                self.assertEqual(len((await receive())["body"]), size)
                await JSONResponse({})(scope, receive, send)
            await LimitRequestBody(endpoint)({"type": "http", "method": "POST"}, receive, send)
            self.assertEqual(sent[0]["status"], status)

    async def request(self, path, *, token="", method="GET", admin=ADMIN, viewer=VIEWER,
                      scheme="http", host="localhost", peer="127.0.0.1", forwarded=None, require_https="0"):
        request = SimpleNamespace(
            url=SimpleNamespace(path=path, scheme=scheme, hostname=host),
            client=SimpleNamespace(host=peer),
            method=method,
            headers={"authorization": f"Bearer {token}"} if token else {},
            state=SimpleNamespace(),
        )
        request.headers.update(forwarded or {})

        async def endpoint(incoming):
            return JSONResponse({"role": getattr(incoming.state, "role", None)})

        with patch.dict(os.environ, {"SPECMIND_ADMIN_TOKEN": admin, "SPECMIND_VIEWER_TOKEN": viewer,
                                     "SPECMIND_REQUIRE_HTTPS": require_https}):
            return await protect_api(request, endpoint)

    async def test_protected_routes_deny_unauthenticated_requests(self):
        for path in ("/access", "/query", "/retrieve", "/index/status", "/index",
                     "/stats", "/health", "/chunks/file", "/chunks/search", "/chunks/type"):
            with self.subTest(path=path):
                response = await self.request(path)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_viewer_can_search_but_only_admin_can_rebuild(self):
        self.assertEqual((await self.request("/query", token=VIEWER, method="POST")).status_code, 200)
        response = await self.request("/index/", token=VIEWER, method="POST")
        self.assertEqual(response.status_code, 403)
        self.assertEqual((await self.request("/index", token=ADMIN, method="POST")).status_code, 200)
        self.assertEqual((await self.request("/access", token=ADMIN + "x")).status_code, 401)

    async def test_missing_or_invalid_configuration_fails_closed(self):
        for admin, viewer in (("", ""), ("weak", VIEWER), (ADMIN, ADMIN), (ADMIN, "weak")):
            with self.subTest(admin_configured=bool(admin), viewer_configured=bool(viewer)):
                self.assertEqual((await self.request("/stats", token=ADMIN, admin=admin, viewer=viewer)).status_code, 503)
        self.assertEqual((await self.request("/", admin="")).status_code, 200)
        self.assertEqual((await self.request("/assets/workspace.js", admin="")).status_code, 200)

    async def test_https_and_direct_loopback_transport(self):
        for host, peer in (("localhost", "127.0.0.1"), ("::1", "::1")):
            self.assertEqual((await self.request("/access", token=ADMIN, host=host, peer=peer)).status_code, 200)
        for kwargs in (
            {"host": "specmind.example"}, {"peer": "192.0.2.10"},
            {"forwarded": {"x-forwarded-proto": "https"}}, {"require_https": "1"},
        ):
            with self.subTest(**kwargs):
                self.assertEqual((await self.request("/access", token=ADMIN, **kwargs)).status_code, 403)
                self.assertEqual((await self.request("/", **kwargs)).status_code, 403)
        response = await self.request("/access", token=ADMIN, scheme="https",
                                      host="specmind.example", peer="192.0.2.10", require_https="1")
        self.assertEqual(response.status_code, 200)


class ClientTransportTests(unittest.TestCase):
    def test_remote_http_is_rejected_before_opening_a_session(self):
        with patch.dict(os.environ, {"SPECMIND_TOKEN": ADMIN}), patch("cli.requests.Session") as session:
            with self.assertRaises(requests.RequestException):
                _get("http://specmind.example", "/access")
            session.assert_not_called()
            self.assertEqual(access_headers("http://[::1]:8000"), {"Authorization": f"Bearer {ADMIN}"})
            self.assertEqual(access_headers("https://specmind.example"), {"Authorization": f"Bearer {ADMIN}"})

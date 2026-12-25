"""Fake credential backend and fake HTTP backend for the MCP tests."""

import json

import httpx

from mcp_server.client import AxiomClient
from mcp_server.credentials import CredentialStore


class MemoryBackend:
    def __init__(self):
        self.data = {}

    def get_password(self, service, account):
        return self.data.get((service, account))

    def set_password(self, service, account, value):
        self.data[(service, account)] = value

    def delete_password(self, service, account):
        del self.data[(service, account)]


def memory(n, content, status="CONFIRMED", confidence=0.8):
    return {
        "id": f"00000000-0000-0000-0000-{n:012d}",
        "user_id": "secret-user-id",
        "type": "SKILL",
        "content": content,
        "structured_data": {"private": "x"},
        "status": status,
        "confidence": confidence,
        "last_observed_at": "2026-01-01T00:00:00Z",
    }


class FakeApi:
    """Mimics the auth contract, including rotation and reuse detection."""

    def __init__(self, memories=()):
        self.memories = list(memories)
        self.requests = []
        self.refresh_token = None
        self.access_token = None
        self.counter = 0
        self.revoked_family = False

    def _issue(self):
        self.counter += 1
        self.refresh_token = f"refresh-secret-{self.counter}"
        self.access_token = f"access-secret-{self.counter}"
        return httpx.Response(200, json={
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "token_type": "bearer",
            "expires_in": 900,
        })

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == "/auth/login":
            if body["password"] != "right-password":
                return httpx.Response(401, json={"detail": "no"})
            self.revoked_family = False
            return self._issue()
        if path == "/auth/refresh":
            if self.revoked_family or body["refresh_token"] != self.refresh_token:
                self.revoked_family = True
                return httpx.Response(401, json={"detail": "no"})
            return self._issue()
        if path == "/auth/logout":
            self.revoked_family = True
            return httpx.Response(204)
        if request.headers.get("authorization") != f"Bearer {self.access_token}":
            return httpx.Response(401, json={"detail": "no"})
        if path == "/memories":
            q = request.url.params["q"].lower()
            items = [m for m in self.memories if q in m["content"].lower()]
            return httpx.Response(200, json={"items": items})
        if path.endswith("/sources"):
            return httpx.Response(200, json={"items": [{
                "source_type": "manual_input",
                "observed_at": "2026-01-01T00:00:00Z",
                "message_id": "do-not-expose",
            }]})
        return httpx.Response(404)


def make(api, backend=None, lock_file=None):
    backend = backend or MemoryBackend()
    http = httpx.Client(base_url="http://127.0.0.1:8000", transport=httpx.MockTransport(api))
    store = CredentialStore("http://127.0.0.1:8000", backend=backend)
    return AxiomClient(http, store, lock_file=lock_file), backend
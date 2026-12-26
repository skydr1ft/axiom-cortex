"""
Authenticated HTTP client for the Axiom Cortex backend.

- Access token: process memory only.
- Refresh token: OS credential store only. The backend rotates it and
  revokes the whole session if an old one is reused, so every
  read -> refresh -> store sequence runs under a thread lock AND a file
  lock (Claude Desktop may run more than one server process).
"""

from __future__ import annotations

import threading
import time
from contextlib import nullcontext

import httpx
from filelock import FileLock, Timeout

from mcp_server.errors import (
    BackendError,
    CredentialStoreError,
    LoginFailedError,
    NotLoggedInError,
)

_LOGIN_HINT = "Not logged in to Axiom Cortex. Run: python run_mcp.py login"
_EXPIRY_MARGIN_SECONDS = 30


def build_http_client(base_url: str) -> httpx.Client:
    # trust_env=False: never send local credentials through a system proxy.
    return httpx.Client(base_url=base_url, timeout=10.0, trust_env=False)


class AxiomClient:
    def __init__(self, http, store, lock_file=None):
        self._http = http
        self._store = store
        self._thread_lock = threading.Lock()
        self._file_lock = (
            FileLock(str(lock_file), timeout=30) if lock_file else nullcontext()
        )
        self._access: str | None = None
        self._expires_at = 0.0
        self._session: str | None = None  # refresh token paired with _access

    def _send(self, method: str, path: str, **kwargs):
        try:
            return self._http.request(method, path, **kwargs)
        except httpx.HTTPError:
            raise BackendError(
                "Cannot reach the Axiom Cortex backend. Is it running?"
            ) from None

    @staticmethod
    def _json(response):
        try:
            return response.json()
        except ValueError:
            raise BackendError("The backend returned an invalid response.") from None

    def _revoke(self, refresh_token: str) -> bool:
        try:
            response = self._send(
                "POST", "/auth/logout", json={"refresh_token": refresh_token}
            )
        except BackendError:
            return False
        return response.status_code == 204

    def _remember(self, tokens: dict) -> None:
        """Persist the new refresh token first, then keep the access token."""
        try:
            refresh_token = tokens["refresh_token"]
            access = tokens["access_token"]
            expires_in = int(tokens["expires_in"])
        except (KeyError, TypeError, ValueError):
            raise BackendError("The backend returned an invalid token response.") from None
        try:
            self._store.set(refresh_token)
        except CredentialStoreError:
            self._revoke(refresh_token)  # never leave an orphaned live session
            self._forget()
            raise
        self._session = refresh_token
        self._access = access
        self._expires_at = time.monotonic() + expires_in

    def _forget(self) -> None:
        self._access = None
        self._session = None
        self._expires_at = 0.0

    def _access_token(self, *, stale: str | None = None) -> str:
        with self._thread_lock:
            try:
                with self._file_lock:
                    stored = self._store.get()
                    if stored is None:  # logged out, possibly by another process
                        self._forget()
                        raise NotLoggedInError(_LOGIN_HINT)
                    usable = (
                        self._access is not None
                        and self._access != stale
                        and stored == self._session
                        and time.monotonic() < self._expires_at - _EXPIRY_MARGIN_SECONDS
                    )
                    if not usable:
                        self._refresh(stored)
                    return self._access
            except Timeout:
                raise BackendError("Another process is holding the session lock.") from None

    def _refresh(self, stored: str) -> None:
        response = self._send("POST", "/auth/refresh", json={"refresh_token": stored})
        if response.status_code == 401:
            self._forget()
            self._store.delete()
            raise NotLoggedInError("The session expired or was revoked. " + _LOGIN_HINT)
        if response.status_code != 200:
            raise BackendError(f"Token refresh failed (HTTP {response.status_code}).")
        self._remember(self._json(response))

    def get(self, path: str, params: dict | None = None):
        return self._request("GET", path, params=params)

    def post(self, path: str, json: dict | None = None):
        return self._request("POST", path, json=json)

    def _request(self, method: str, path: str, **kwargs):
        """Authenticated call; retries once with a new token after a 401."""
        token = self._access_token()
        for attempt in (1, 2):
            response = self._send(
                method, path,
                headers={"Authorization": f"Bearer {token}"}, **kwargs,
            )
            if response.status_code != 401 or attempt == 2:
                break
            token = self._access_token(stale=token)
        if response.status_code not in (200, 201):
            raise BackendError(self._error_message(response))
        return self._json(response)

    def _error_message(self, response) -> str:
        """Pass on the backend's own short explanation for expected refusals."""
        if response.status_code in (404, 409, 422):
            try:
                detail = response.json()["detail"]
            except (ValueError, KeyError, TypeError):
                detail = None
            if isinstance(detail, str):
                return detail[:400]
        return f"Backend request failed (HTTP {response.status_code})."

    def login(self, email: str, password: str) -> None:
        with self._thread_lock, self._file_lock:
            previous = self._store.get()
            response = self._send(
                "POST", "/auth/login", json={"email": email, "password": password}
            )
            if response.status_code in (401, 422):
                raise LoginFailedError("Invalid email or password.")
            if response.status_code != 200:
                raise BackendError(f"Login failed (HTTP {response.status_code}).")
            self._remember(self._json(response))
            if previous:
                self._revoke(previous)

    def logout(self, *, local_only: bool = False) -> bool:
        """Revoke and delete the session. Returns False if there was none."""
        with self._thread_lock, self._file_lock:
            stored = self._store.get()
            if stored is None:
                return False
            if not local_only and not self._revoke(stored):
                raise BackendError(
                    "Could not revoke the session, so it was kept. Start the backend "
                    "and retry, or use 'logout --local-only'."
                )
            self._store.delete()
            self._forget()
            return True
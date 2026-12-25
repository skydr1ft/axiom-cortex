"""Non-secret settings. No credential is ever read from the environment."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from mcp_server.errors import ConfigError

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def base_url() -> str:
    """AXIOM_BASE_URL or the local default. Plain http only for loopback."""
    url = os.environ.get("AXIOM_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError("AXIOM_BASE_URL must be an http(s) URL.")
    if parts.username or parts.password:
        raise ConfigError("AXIOM_BASE_URL must not contain credentials.")
    if parts.scheme == "http" and parts.hostname not in _LOOPBACK:
        raise ConfigError("Plain http is only allowed for a local backend; use https.")
    return url


def lock_path() -> Path:
    """Lock file guarding token rotation across processes. Holds no data."""
    folder = Path.home() / ".axiom-cortex"
    folder.mkdir(exist_ok=True)
    return folder / "mcp-token.lock"
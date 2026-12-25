"""
Refresh token storage in the operating system's credential store.

Only explicitly allowed OS backends are used. keyring's automatic backend
selection is deliberately bypassed, so an installed plaintext backend or
PYTHON_KEYRING_BACKEND can never become a silent fallback.
"""

from __future__ import annotations

import sys

from mcp_server.errors import CredentialStoreError

SERVICE_NAME = "axiom-cortex-mcp"
_UNAVAILABLE = (
    "The operating system credential store is not available, so the session "
    "cannot be stored securely. Nothing was written to disk."
)


def _os_backend():
    try:
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring as Backend
        elif sys.platform == "darwin":
            from keyring.backends.macOS import Keyring as Backend
        else:
            from keyring.backends.SecretService import Keyring as Backend
        if Backend.priority <= 0:  # raises when the backend is not usable
            raise CredentialStoreError(_UNAVAILABLE)
        return Backend()
    except CredentialStoreError:
        raise
    except Exception:
        raise CredentialStoreError(_UNAVAILABLE) from None


class CredentialStore:
    """One refresh token per backend URL."""

    def __init__(self, account: str, backend=None):
        self._account = account
        self._backend = backend

    def _get_backend(self):
        if self._backend is None:
            self._backend = _os_backend()
        return self._backend

    def check(self) -> None:
        """Fail early (before asking for a password) if the store is unusable."""
        self.get()

    def get(self) -> str | None:
        try:
            return self._get_backend().get_password(SERVICE_NAME, self._account)
        except CredentialStoreError:
            raise
        except Exception:
            raise CredentialStoreError(_UNAVAILABLE) from None

    def set(self, token: str) -> None:
        try:
            self._get_backend().set_password(SERVICE_NAME, self._account, token)
        except CredentialStoreError:
            raise
        except Exception:
            raise CredentialStoreError(_UNAVAILABLE) from None

    def delete(self) -> None:
        if self.get() is None:
            return
        try:
            self._get_backend().delete_password(SERVICE_NAME, self._account)
        except Exception:
            raise CredentialStoreError(
                "Could not remove the stored session from the credential store."
            ) from None
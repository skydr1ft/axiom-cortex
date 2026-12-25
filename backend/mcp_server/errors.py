"""Errors whose messages are safe to show to the user (no secrets, no bodies)."""


class AxiomError(Exception):
    """Base class for user-facing MCP errors."""


class ConfigError(AxiomError):
    pass


class CredentialStoreError(AxiomError):
    pass


class NotLoggedInError(AxiomError):
    pass


class LoginFailedError(AxiomError):
    pass


class BackendError(AxiomError):
    pass
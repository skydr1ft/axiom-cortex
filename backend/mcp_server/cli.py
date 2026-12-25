"""login / logout / status / serve. No secret is accepted as an argument."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
import warnings

from mcp_server import config
from mcp_server.client import AxiomClient, build_http_client
from mcp_server.credentials import CredentialStore
from mcp_server.errors import AxiomError, LoginFailedError


def make_client() -> AxiomClient:
    url = config.base_url()
    return AxiomClient(
        build_http_client(url), CredentialStore(url), lock_file=config.lock_path()
    )


def _read_password() -> str:
    with warnings.catch_warnings():
        # getpass falls back to visible input with only a warning: refuse that.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Password (hidden): ")
        except getpass.GetPassWarning:
            raise LoginFailedError(
                "Cannot read the password without echo. Use a normal terminal."
            ) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run_mcp.py", description="Axiom Cortex MCP server")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the stdio MCP server (default)")
    sub.add_parser("login", help="sign in and store the session in the OS credential store")
    logout = sub.add_parser("logout", help="revoke and remove the stored session")
    logout.add_argument("--local-only", action="store_true", help="only delete locally")
    sub.add_parser("status", help="check that the stored session works")
    args = parser.parse_args(argv)
    command = args.command or "serve"

    # stdout belongs to the MCP protocol; all logging goes to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

    try:
        if command == "serve":
            from mcp_server.server import build_server

            build_server(make_client).run("stdio")
            return 0

        client = make_client()
        if command == "login":
            client._store.check()
            email = input("Email: ").strip()
            client.login(email, _read_password())
            print("Logged in. The session is stored in the OS credential store.")
        elif command == "logout":
            done = client.logout(local_only=args.local_only)
            print("Logged out." if done else "There was no stored session.")
        else:
            profile = client.get("/auth/me")
            print(f"Session OK for {profile['email']}.")
        return 0
    except AxiomError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("Cancelled.", file=sys.stderr)
        return 130
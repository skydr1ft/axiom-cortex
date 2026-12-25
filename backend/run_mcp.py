"""
Entry point for the Axiom Cortex MCP server (TASK 21).

Usable from any working directory (Claude Desktop does not start servers
in the repository), because Python puts this file's folder on sys.path.

    python run_mcp.py login | logout | status | serve
"""

from mcp_server.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
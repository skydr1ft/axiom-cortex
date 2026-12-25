"""The MCP server: exactly one read-only tool, search_memory."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from mcp_server import search
from mcp_server.errors import AxiomError


def build_server(client_factory) -> MCPServer:
    """client_factory is called lazily, so listing tools needs no credentials."""
    server = MCPServer("axiom-cortex", log_level="WARNING")
    cache: list = []

    @server.tool(
        name="search_memory",
        description=(
            "Search the signed-in user's saved memories (facts, preferences, "
            "projects, skills) in Axiom Cortex. Use short keywords. Only "
            "confirmed memories are returned."
        ),
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def search_memory(
        query: Annotated[str, Field(min_length=1, max_length=search.MAX_QUERY_CHARS)],
        limit: Annotated[int, Field(ge=1, le=search.MAX_LIMIT)] = search.DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        try:
            if not cache:
                cache.append(client_factory())
            return search.search_memory(cache[0], query, limit)
        except (AxiomError, ValueError) as exc:
            raise ToolError(str(exc)) from None
        except Exception:
            raise ToolError("search_memory failed unexpectedly.") from None

    return server
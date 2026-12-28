import json
import sys
from pathlib import Path

import anyio
import pytest
from mcp import Client, StdioServerParameters, stdio_client

from mcp_server import search
from mcp_server.server import build_server
from tests.mcp_fakes import FakeApi, make, memory

BACKEND_DIR = Path(__file__).resolve().parents[1]


def client_for(*memories):
    api = FakeApi(memories)
    client, _ = make(api)
    client.login("a@b.co", "right-password")
    return client, api


def call(server, arguments):
    async def run():
        async with Client(server) as mcp:
            return await mcp.call_tool("search_memory", arguments)

    return anyio.run(run)


def test_stdio_server_starts_and_exposes_the_memory_tools(tmp_path):
    params = StdioServerParameters(
        command=sys.executable, args=[str(BACKEND_DIR / "run_mcp.py")], cwd=str(tmp_path)
    )

    async def run():
        with anyio.fail_after(30):
            async with Client(stdio_client(params)) as mcp:
                return (await mcp.list_tools()).tools

    tools = {t.name: t for t in anyio.run(run)}
    assert set(tools) == {
        "search_memory", "create_memory", "list_memory_candidates", "confirm_memory",
        "reject_memory", "propose_memory_update", "forget_memory",
        "save_conversation", "list_conversations", "read_conversation",
        "propose_memory_from_conversation", "flag_conflict",
    }
    for tool in tools.values():
        assert "user_id" not in tool.input_schema["properties"]
    assert tools["forget_memory"].annotations.destructive_hint is True
    schema = tools["search_memory"].input_schema
    assert set(schema["properties"]) == {"query", "limit"}
    assert schema["required"] == ["query"]
    assert schema["properties"]["limit"]["maximum"] == 10
    assert schema["properties"]["limit"]["default"] == 5


def test_tool_returns_only_needed_fields():
    client, _ = client_for(memory(1, "User likes Python"))
    result = call(build_server(lambda: client), {"query": "python"})
    assert not result.is_error
    payload = result.structured_content
    assert payload["count"] == 1
    assert set(payload["results"][0]) == {
        "id", "content", "type", "status", "confidence", "last_observed_at", "sources"
    }
    text = json.dumps(payload)
    for hidden in ("secret-user-id", "do-not-expose", "private", "secret-1"):
        assert hidden not in text


@pytest.mark.parametrize(
    "arguments",
    [{}, {"query": ""}, {"query": "   "}, {"query": "x" * 201},
     {"query": "a", "limit": 0}, {"query": "a", "limit": 11}],
)
def test_invalid_input_is_rejected(arguments):
    client, api = client_for()
    before = len(api.requests)
    result = call(build_server(lambda: client), arguments)
    assert result.is_error
    assert len(api.requests) == before


def test_errors_reach_claude_without_secrets():
    api = FakeApi()
    client, _ = make(api)  # never logged in
    result = call(build_server(lambda: client), {"query": "python"})
    assert result.is_error
    assert "run_mcp.py login" in result.content[0].text

    def broken():
        raise RuntimeError("refresh-secret-99 leaked?")

    result = call(build_server(broken), {"query": "python"})
    assert result.is_error
    assert "refresh-secret" not in result.content[0].text


def test_only_confirmed_memories_are_returned():
    client, api = client_for(
        memory(1, "python confirmed"),
        *[memory(i, f"python {s}", status=s) for i, s in enumerate(
            ["CANDIDATE", "UNCERTAIN", "CONFLICTED", "SUPERSEDED", "ARCHIVED"], start=2)],
    )
    out = search.search_memory(client, "python")
    assert [r["content"] for r in out["results"]] == ["python confirmed"]
    listed = [r for r in api.requests if r.url.path == "/memories"]
    assert all(r.url.params["status"] == "CONFIRMED" for r in listed)


def test_natural_language_query_matches_by_keywords_and_ranks():
    client, _ = client_for(
        memory(1, "Writes Python"),
        memory(2, "Python backend with FastAPI"),
        memory(3, "Plays chess"),
    )
    out = search.search_memory(client, "what about python and fastapi")
    assert [r["content"] for r in out["results"]] == [
        "Python backend with FastAPI", "Writes Python"
    ]


def test_result_limit_and_response_size_limit():
    client, _ = client_for(*[memory(i, "python " + "y" * 900) for i in range(20)])
    assert search.search_memory(client, "python", limit=3)["count"] == 3
    out = search.search_memory(client, "python", limit=10)
    assert out["truncated"] is True
    assert len(json.dumps(out["results"])) <= search.MAX_RESPONSE_CHARS
    assert all(len(r["content"]) <= search.MAX_CONTENT_CHARS + 1 for r in out["results"])
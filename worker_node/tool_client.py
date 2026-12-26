"""Talks to one tool over MCP: what it offers, and one call. A new connection each time."""

import asyncio
import logging
import os

from pydantic import ValidationError

from .tool_models import Function, ToolServer

log = logging.getLogger(__name__)
CALL_SECONDS, MAX_REPLY = 45, 12_000  # Seconds, then characters.


def _client(server: ToolServer, key: str | None, quiet):
    """Imported here: the worker must run without the package, only without tools."""
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters, get_default_environment, stdio_client
    if server.command:
        env = get_default_environment() | ({server.key_name: key} if key else {})  # Nothing else of ours.
        return Client(stdio_client(StdioServerParameters(command=server.command[0], args=server.command[1:],
                                                         env=env), errlog=quiet)), None
    import httpx2
    from mcp.client.streamable_http import streamable_http_client
    sent = {server.key_name: f"Bearer {key}" if server.key_name.lower() == "authorization" else key} if key else {}
    http = httpx2.AsyncClient(headers=sent, timeout=CALL_SECONDS)  # Follows no redirect with the key.
    return Client(streamable_http_client(server.url, http_client=http)), http


async def _with(server: ToolServer, key: str | None, work):
    with open(os.devnull, "w") as quiet:  # A program's own messages could hold its key.
        client, http = _client(server, key, quiet)
        try:
            async with asyncio.timeout(CALL_SECONDS), client as open_client:
                return await work(open_client)
        finally:
            if http:
                await http.aclose()


async def functions(server: ToolServer, key: str | None = None) -> list[tuple[Function, bool]]:
    """What a tool offers, and whether its maker marks each function as read-only."""
    async def work(client):
        found, cursor = [], None
        while len(found) < 100:
            page = await client.list_tools(cursor=cursor)
            found += page.tools
            cursor = page.next_cursor
            if not cursor:
                break
        return found

    out = []
    for tool in await _with(server, key, work):
        schema = tool.input_schema or {}
        kinds = {k: str(v.get("type", "any"))[:20] for k, v in list((schema.get("properties") or {}).items())[:20]
                 if isinstance(v, dict)}
        try:
            made = Function(name=tool.name, description=" ".join((tool.description or "").split())[:400],
                            arguments=kinds, required=[r for r in schema.get("required") or [] if r in kinds])
        except ValidationError:
            continue
        out.append((made, bool(tool.annotations and tool.annotations.read_only_hint)))
    return out


async def call(server: ToolServer, key: str | None, function: str, arguments: dict) -> str:
    """The answer as text. Trouble with a tool is told to the model; it never fails the task."""
    try:
        reply = await _with(server, key, lambda client: client.call_tool(function, arguments))
    except Exception as exc:  # Also an ExceptionGroup from a program that ended.
        log.warning("tool %s.%s: %s", server.id, function, type(exc).__name__)
        return "The tool did not answer. Go on without it."
    texts = [b.text if getattr(b, "type", "") == "text" else f"[{getattr(b, 'type', 'part')} left out]"
             for b in reply.content]
    text = "\n".join(texts).strip() or "The tool gave no text."
    if len(text) > MAX_REPLY:
        text = f"{text[:MAX_REPLY]}\n[cut here: only the first {MAX_REPLY} of {len(text)} characters are shown]"
    return ("The tool reported a problem: " if reply.is_error else "") + text

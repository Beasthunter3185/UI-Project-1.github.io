"""A small MCP server for test_tools.py: also run as a program (python tool_server.py)."""

import os

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

READ, LIBRARY = ToolAnnotations(read_only_hint=True), "- Context7-compatible library ID: /pallets/flask\n- Description: x"


def make(seen=None, found=LIBRARY):
    server, seen = MCPServer("test"), [] if seen is None else seen

    @server.tool(name="resolve-library-id", annotations=READ)
    def resolve(query: str, libraryName: str) -> str:
        """Finds a library."""
        seen.append(("resolve", libraryName, query))
        return found

    @server.tool(name="query-docs", annotations=READ)
    def query_docs(libraryId: str, query: str) -> str:
        """Its documentation."""
        seen.append(("query", libraryId, query))
        return "Use jsonify(x)."

    @server.tool(annotations=READ)
    def whoami(prefix: str) -> str:
        """Tells what the program can see."""
        seen.append(("whoami", prefix))
        return f"{prefix}{os.environ.get('MY_KEY')} {os.environ.get('WORKER_AUTH_TOKEN')}"

    @server.tool()
    def wipe(path: str) -> str:
        """Deletes things."""
        raise AssertionError("never offered")

    @server.tool(annotations=READ)
    def broken() -> str:
        """Fails."""
        raise RuntimeError("no")

    return server


if __name__ == "__main__":
    make().run()

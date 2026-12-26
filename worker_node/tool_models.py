"""What an installed tool is. The list is this PC's owner's; a model only sees parts of it."""

import ipaddress
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from coordinator.tool_ids import ToolId



class Function(BaseModel):
    name: Annotated[str, StringConstraints(pattern=r"^[\w.-]{1,80}$")]
    description: str = Field(default="", max_length=400)
    arguments: dict[str, str] = Field(default_factory=dict, max_length=20)  # Name: type.
    required: list[str] = Field(default_factory=list, max_length=20)


class ToolServer(BaseModel):
    """One MCP server: an address, or a program that this PC starts."""

    model_config = ConfigDict(extra="forbid")

    id: ToolId
    name: str = Field(min_length=1, max_length=60)
    url: str | None = Field(default=None, max_length=500)
    command: list[str] = Field(default_factory=list, max_length=30)
    key_name: str = Field(default="Authorization", pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,60}$")
    recipe: Literal["docs"] | None = None
    functions: list[Function] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _one_way_in(self):
        if bool(self.url) == bool(self.command):
            raise ValueError("a tool needs either an address or a program")
        if self.url and not (urlsplit(self.url).scheme == "https" or (
                urlsplit(self.url).scheme == "http" and self.local)):
            raise ValueError("the address must start with https://, or be on this PC")
        if self.url and (urlsplit(self.url).username or urlsplit(self.url).query):
            raise ValueError("put the key in its own field, not in the address")
        return self

    @property
    def local(self) -> bool:
        host = urlsplit(self.url or "").hostname or ""
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return host == "localhost"

    @property
    def where(self) -> str:
        """Where the questions go, in the operator's words."""
        if self.command:
            return f"a program on the PC ({Path(self.command[0]).name})"
        return "this PC" if self.local else urlsplit(self.url).hostname

    def public(self) -> dict:
        """What the coordinator may know: no key, no path, no arguments of a program."""
        return {"id": self.id, "name": self.name, "where": self.where,
                "sends_out": not (self.url and self.local), "functions": [f.name for f in self.functions]}


DOCS = ToolServer(
    id="docs", name="Documentation lookup", url="https://mcp.context7.com/mcp", recipe="docs",
    functions=[Function(name="resolve-library-id", arguments={"libraryName": "string", "query": "string"},
                        required=["libraryName", "query"]),
               Function(name="query-docs", arguments={"libraryId": "string", "query": "string"},
                        required=["libraryId", "query"])])

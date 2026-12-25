"""Names of tools, shared by the schemas that carry them."""

import json
from typing import Annotated

from pydantic import BeforeValidator, StringConstraints

ToolId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,29}$")]
# A JSON list in the database, a list everywhere else.
StoredTools = Annotated[list[ToolId], BeforeValidator(lambda v: json.loads(v) if isinstance(v, str) else v or [])]

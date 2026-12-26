"""Entry point, run from the repository root: python -m worker_node"""

import asyncio
import logging
import sys

from pydantic import ValidationError

from .agent import Agent
from .client import AuthError
from .config import ENV_NAMES, load_settings
from .runner import OllamaRunner


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = load_settings()
    except ValidationError as exc:
        # Print names and reasons only; input values could include the token.
        for error in exc.errors():
            name = ENV_NAMES.get(str(error["loc"][0]), "") if error["loc"] else ""
            print(f"config error: {name} {error['msg']}".replace("  ", " "), file=sys.stderr)
        sys.exit(2)

    agent = Agent(settings, OllamaRunner(str(settings.ollama_url), settings.context_tokens))
    try:
        asyncio.run(agent.run())
    except* KeyboardInterrupt:
        pass
    except* AuthError as group:
        print(group.exceptions[0], file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

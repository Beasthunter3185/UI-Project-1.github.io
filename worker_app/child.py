"""The worker process under the app. Reports its state as JSON lines and stops cleanly when the
host closes its input, which also happens if the host itself ends."""

import asyncio
import json
import logging
import os
import sys
import threading

from worker_node.agent import Agent
from worker_node.client import AuthError
from worker_node.config import load_settings
from worker_node.runner import OllamaRunner


def _state(agent: Agent) -> dict:
    return {"connected": agent._registered, "compute": agent.jobs.compute_enabled,
            "busy": bool(agent.jobs.lease_ids()), "model": agent.executor.active_model,
            "load": agent.load.model_dump() if agent.load else None}


async def _report(agent: Agent) -> None:
    last = None
    while True:
        now = _state(agent)
        if now != last:
            print(json.dumps(now), flush=True)
            last = now
        await asyncio.sleep(1)


async def _main() -> None:
    settings = load_settings()
    agent = Agent(settings, OllamaRunner(str(settings.ollama_url), settings.context_tokens))
    loop, work = asyncio.get_running_loop(), asyncio.create_task(agent.run())

    def wait_for_host():
        while os.read(0, 1024):  # Not sys.stdin: Python crashes if it exits during such a read.
            pass
        loop.call_soon_threadsafe(work.cancel)

    threading.Thread(target=wait_for_host, daemon=True).start()
    report = asyncio.create_task(_report(agent))
    try:
        await work  # Its own shutdown gives running work back to the coordinator.
    except asyncio.CancelledError:
        pass
    finally:
        report.cancel()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    code = 0
    try:
        asyncio.run(_main())
    except* AuthError:
        code = 3  # Access was withdrawn: starting again would not help.
    return code


if __name__ == "__main__":
    sys.exit(main())

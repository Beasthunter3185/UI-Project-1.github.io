"""Print a run's story in a terminal: python -m coordinator.run_story_cli RUN_ID [--json]

Needs DASHBOARD_AUTH_TOKEN (never printed) and COORDINATOR_URL (default http://127.0.0.1:8000).
The same story is at GET /runs/{run_id}/story and at the top of the run's summary.md.
"""

import argparse
import os
import sys
from datetime import datetime

import httpx

from .run_story import RunStory, as_text
from .setup_check import DEFAULT_URL


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M:%S")  # This computer's time zone.


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show what happened in a run.")
    parser.add_argument("run_id")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    token = os.environ.get("DASHBOARD_AUTH_TOKEN", "").strip()
    if not token:
        print("Set DASHBOARD_AUTH_TOKEN first (it is never printed).", file=sys.stderr)
        return 2
    url = os.environ.get("COORDINATOR_URL", "").strip() or DEFAULT_URL
    try:
        reply = httpx.get(f"{url.rstrip('/')}/runs/{args.run_id}/story", timeout=10, trust_env=False,
                          headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        print(f"Could not reach {url} ({type(exc).__name__}).", file=sys.stderr)
        return 2
    if reply.status_code == 404:
        print(f"No run {args.run_id} (or the coordinator is older than the run story).", file=sys.stderr)
        return 1
    if not reply.is_success:
        print(f"The coordinator answered HTTP {reply.status_code}.", file=sys.stderr)
        return 2
    story = RunStory.model_validate(reply.json())
    print(reply.text if args.json else "\n".join([f"Run {story.run_id}: {story.topic}", "",
                                                   *as_text(story, _clock)]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

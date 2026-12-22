"""Read-only check: are the dashboard presets / configured defaults still live?

    python scripts/check_provider_catalogs.py [--db coordinator/state.db] [--model KIND=ID ...]

Keys come from GEMINI_API_KEY, GROQ_API_KEY and OPENROUTER_API_KEY and are never printed.
Checks the non-empty preset models in dashboard/providers.js, every enabled provider's
default_model when --db is given (opened read-only), and any --model pairs.
Exit: 0 all present, 1 a default model is missing, 2 a catalog could not be read.
"""

import argparse
import os
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coordinator import model_catalog  # noqa: E402
from coordinator.providers import DEFAULT_URLS  # noqa: E402

ENV_KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY",
            "openrouter": "OPENROUTER_API_KEY"}
_PRESET = re.compile(r'^\s*(\w+):\s*\{\s*kind:\s*"(\w+)".*?model:\s*"([^"]*)"', re.M)


def preset_models(source: Path = ROOT / "dashboard" / "providers.js") -> list[tuple[str, str, str]]:
    """(source, kind, model) for each PRESETS entry that names a model."""
    block = re.search(r"const PRESETS = \{(.*?)\n\};", source.read_text(encoding="utf-8"), re.S)
    return [(f"preset:{name}", kind, model)
            for name, kind, model in _PRESET.findall(block.group(1) if block else "") if model]


def db_models(path: Path) -> list[tuple[str, str, str]]:
    """Enabled providers only: disabled rows are never read into the check."""
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT label, kind, default_model FROM providers "
                            "WHERE enabled = 1").fetchall()
    return [(f"db:{label}", kind, model) for label, kind, model in rows]


def main(argv=None, env=None, transport=None, out=print) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path)
    parser.add_argument("--model", action="append", default=[], metavar="KIND=ID")
    args = parser.parse_args(argv)
    env = os.environ if env is None else env

    wanted = preset_models()
    wanted += [(f"arg:{pair}", *pair.split("=", 1)) for pair in args.model if "=" in pair]
    if args.db:
        wanted += db_models(args.db)

    status, live = 0, {}
    for kind in sorted({kind for _, kind, _ in wanted}):
        key = env.get(ENV_KEYS.get(kind, ""), "")
        if kind not in ENV_KEYS or not key:
            out(f"SKIP  {kind}: no {ENV_KEYS.get(kind, 'env key supported')} set")
            continue
        try:
            live[kind] = set(model_catalog.fetch(
                {"kind": kind, "base_url": DEFAULT_URLS[kind]}, key, transport))
            out(f"OK    {kind}: {len(live[kind])} live chat models")
        except model_catalog.CatalogError as exc:  # Message is status-only, never a body.
            out(f"ERROR {kind}: {exc}")
            status = max(status, 2)
    for source, kind, model in wanted:
        if kind in live:
            found = model.removeprefix("models/") in live[kind]
            out(f"{'present' if found else 'MISSING'}  {kind}  {model}  ({source})")
            if not found and status == 0:
                status = 1  # An unreadable catalog (2) outranks a missing model.
    return status


if __name__ == "__main__":
    sys.exit(main())

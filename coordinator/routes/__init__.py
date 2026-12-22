"""REST control endpoints. Each route declares which bearer token may call it."""

from fastapi import APIRouter

from . import (config, fanout, limits, loops, nodes, notifications, providers, repos, runs,
               schematics, sources, tasks, usage)

router = APIRouter()
for module in (nodes, tasks, runs, providers, loops, fanout, limits, notifications, usage, repos,
               schematics, sources, config):
    router.include_router(module.router)

"""REST control endpoints. Each route declares which bearer token may call it."""

from fastapi import APIRouter

from . import (config, enroll, fanout, limits, loops, nodes, notifications, providers, publish, repos, runs,
               schematics, sources, tasks, usage)

router = APIRouter()
for module in (nodes, tasks, runs, providers, loops, fanout, limits, notifications, usage, repos,
               schematics, sources, config, publish, enroll):
    router.include_router(module.router)

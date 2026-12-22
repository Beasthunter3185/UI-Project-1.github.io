"""REST control endpoints. Each route declares which bearer token may call it."""

from fastapi import APIRouter

from . import fanout, limits, loops, nodes, notifications, providers, repos, runs, tasks, usage

router = APIRouter()
for module in (nodes, tasks, runs, providers, loops, fanout, limits, notifications, usage, repos):
    router.include_router(module.router)

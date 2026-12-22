"""REST control endpoints. Each route declares which bearer token may call it."""

from fastapi import APIRouter

from . import fanout, limits, loops, nodes, providers, runs, tasks

router = APIRouter()
for module in (nodes, tasks, runs, providers, loops, fanout, limits):
    router.include_router(module.router)

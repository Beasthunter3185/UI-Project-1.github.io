"""REST control endpoints. Each route declares which bearer token may call it."""

from fastapi import APIRouter

from . import nodes, runs, tasks

router = APIRouter()
for module in (nodes, tasks, runs):
    router.include_router(module.router)

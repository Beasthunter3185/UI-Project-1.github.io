"""REST control endpoints. Each route declares which bearer token may call it."""

from fastapi import APIRouter

from . import (assistant, workspaces, config, enroll, fanout, limits, loops, model_checks, nodes, notifications, preflight, providers, publish, repos,
               runs, schematics, sources, tasks, usage, voice)

router = APIRouter()
for module in (nodes, tasks, runs, providers, loops, fanout, limits, notifications, usage, repos,
               schematics, sources, config, publish, enroll, preflight, model_checks, assistant, workspaces, voice):
    router.include_router(module.router)

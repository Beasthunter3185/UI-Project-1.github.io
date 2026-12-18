"""Typed HTTP client for the coordinator's worker endpoints."""

from typing import TypeVar

import httpx
from pydantic import BaseModel

from coordinator.models import (AdvanceRequest, ClaimRequest, ClaimResponse, FailRequest,
                                HeartbeatRequest, HeartbeatResponse, Node,
                                RegisterRequest, Stage, Task)

from .schemas import LeaseLost

Reply = TypeVar("Reply", bound=BaseModel)


class CoordinatorError(Exception):
    """The request failed; nothing is known about whether state changed."""


class AuthError(CoordinatorError):
    """The token was rejected. Retrying cannot fix this."""


class UnknownNode(CoordinatorError):
    """HTTP 404: the coordinator does not know this node (or task)."""


class CoordinatorClient:
    def __init__(self, base_url: str, token: str, node_id: str):
        self.node_id = node_id
        # trust_env=False keeps the token away from any system HTTP proxy.
        self._http = httpx.AsyncClient(
            base_url=base_url, headers={"Authorization": f"Bearer {token}"},
            timeout=10, trust_env=False)

    async def _post(self, path: str, body: BaseModel, reply: type[Reply]) -> Reply:
        try:
            response = await self._http.post(path, json=body.model_dump(mode="json"))
            if response.status_code == 409:
                raise LeaseLost(response.text[:200])
            if response.status_code in (401, 403):
                raise AuthError(f"coordinator rejected WORKER_AUTH_TOKEN ({response.status_code})")
            if response.status_code == 404:
                raise UnknownNode(response.text[:200])
            if not response.is_success:
                raise CoordinatorError(f"HTTP {response.status_code} from {path}")
            return reply.model_validate_json(response.content)
        except (httpx.HTTPError, ValueError) as exc:
            raise CoordinatorError(f"{path}: {exc!r}") from exc

    async def register(self, hardware: dict) -> Node:
        body = RegisterRequest(node_id=self.node_id, hardware=hardware)
        return await self._post("/nodes/register", body, Node)

    async def heartbeat(self, lease_ids: list[str]) -> HeartbeatResponse:
        return await self._post(f"/nodes/{self.node_id}/heartbeat",
                                HeartbeatRequest(lease_ids=lease_ids), HeartbeatResponse)

    async def claim(self) -> ClaimResponse:
        return await self._post("/tasks/claim", ClaimRequest(node_id=self.node_id),
                                ClaimResponse)

    async def advance(self, task_id: str, lease_id: str, to_stage: Stage) -> Task:
        body = AdvanceRequest(node_id=self.node_id, lease_id=lease_id, to_stage=to_stage)
        return await self._post(f"/tasks/{task_id}/advance", body, Task)

    async def fail(self, task_id: str, lease_id: str, reason: str) -> Task:
        body = FailRequest(node_id=self.node_id, lease_id=lease_id, reason=reason[:500])
        return await self._post(f"/tasks/{task_id}/fail", body, Task)

    async def aclose(self) -> None:
        await self._http.aclose()

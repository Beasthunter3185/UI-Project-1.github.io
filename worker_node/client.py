"""Typed HTTP client for the coordinator's worker endpoints."""

import hashlib
from typing import TypeVar

import httpx
from pydantic import BaseModel

from coordinator.artifacts import MAX_ARTIFACT_BYTES
from coordinator.gate_models import CheckResult, GateOutcome
from coordinator.loop_schema import ProgressReport, ProgressRequest
from coordinator.models import (AdvanceRequest, LiveReport, LookReport, ClaimRequest, ClaimResponse, DeskReport, DeskState, FailRequest,
                                GateReport, HeartbeatRequest, HeartbeatResponse, ListingReport, Node,
                                RegisterRequest, ReplyRequest, Stage, Task, UploadLease, UploadLeaseRequest,
                                Verdict, VerdictRequest)
from coordinator.usage import Usage, UsageReport

from .schemas import LeaseLost

Reply = TypeVar("Reply", bound=BaseModel)
# Run artifacts are JSON results; sent as a raw body, not multipart.
_UPLOAD_TYPE = "application/json"


class CoordinatorError(Exception):
    """The request failed; nothing is known about whether state changed."""


class AuthError(CoordinatorError):
    """The token was rejected. Retrying cannot fix this."""


class UnknownNode(CoordinatorError):
    """HTTP 404: the coordinator does not know this node (or task)."""


class UploadRejected(CoordinatorError):
    """The coordinator will never accept this upload, so do not retry."""


class ProgressReply(BaseModel):
    checkpoint_id: int


class CoordinatorClient:
    def __init__(self, base_url: str, token: str, node_id: str):
        self.node_id = node_id
        # trust_env=False keeps the token away from any system HTTP proxy.
        self._http = httpx.AsyncClient(
            base_url=base_url, headers={"Authorization": f"Bearer {token}"},
            timeout=10, trust_env=False)

    @staticmethod
    def _check(response: httpx.Response, path: str) -> None:
        if response.status_code == 409:
            raise LeaseLost(response.text[:200])
        if response.status_code in (401, 403):
            raise AuthError(f"coordinator rejected WORKER_AUTH_TOKEN ({response.status_code})")
        if response.status_code == 404:
            raise UnknownNode(response.text[:200])
        if not response.is_success:
            raise CoordinatorError(f"HTTP {response.status_code} from {path}")

    async def _post(self, path: str, body: BaseModel, reply: type[Reply]) -> Reply:
        try:
            # Unset fields are left out: an older coordinator refuses ones it does not know.
            response = await self._http.post(
                path, json=body.model_dump(mode="json", exclude_unset=True))
            self._check(response, path)
            return reply.model_validate_json(response.content)
        except (httpx.HTTPError, ValueError) as exc:
            raise CoordinatorError(f"{path}: {exc!r}") from exc

    async def register(self, hardware: dict, **capabilities) -> Node:
        body = RegisterRequest(node_id=self.node_id, hardware=hardware, **capabilities)
        return await self._post("/nodes/register", body, Node)

    async def heartbeat(self, lease_ids: list[str], **capabilities) -> HeartbeatResponse:
        body = HeartbeatRequest(lease_ids=lease_ids, **capabilities)
        return await self._post(f"/nodes/{self.node_id}/heartbeat", body, HeartbeatResponse)

    async def claim(self, repos: list[str] | None = None, without_model: bool = False) -> ClaimResponse:
        extra = {**({"repos": repos} if repos else {}), **({"without_model": True} if without_model else {})}
        return await self._post("/tasks/claim", ClaimRequest(node_id=self.node_id, **extra),
                                ClaimResponse)

    async def progress(self, task_id: str, lease_id: str, report: ProgressReport) -> None:
        body = ProgressRequest(node_id=self.node_id, lease_id=lease_id, report=report)
        await self._post(f"/tasks/{task_id}/progress", body, ProgressReply)

    async def gate(self, task_id: str, lease_id: str, head_sha: str,
                   results: list[CheckResult],
                   changed_files: list[str] | None = None,
                   failing: dict[str, list[str]] | None = None) -> GateOutcome:
        # Sent only for a scoped task, which an older coordinator never hands out.
        extra = {} if changed_files is None else {"changed_files": changed_files}
        if failing:  # Only for the fix of a bug, which an older coordinator does not know either.
            extra["failing"] = failing
        body = GateReport(node_id=self.node_id, lease_id=lease_id, head_sha=head_sha,
                          results=results, **extra)
        return await self._post(f"/tasks/{task_id}/gate", body, GateOutcome)

    async def upload(self, run_id: str, task_id: str, lease_id: str, role: str,
                     filename: str, data: bytes) -> None:
        path = f"/runs/{run_id}/artifacts"
        headers = {"X-Task-Id": task_id, "X-Node-Id": self.node_id,
                   "X-Lease-Id": lease_id, "Content-Type": _UPLOAD_TYPE}
        try:
            response = await self._http.post(
                path, content=data, headers=headers, timeout=60,
                params={"role": role, "filename": filename})
        except httpx.HTTPError as exc:
            raise CoordinatorError(f"{path}: {exc!r}") from exc
        if response.status_code in (404, 413, 422):
            raise UploadRejected(f"HTTP {response.status_code}: {response.text[:200]}")
        self._check(response, path)

    async def download(self, run_id: str, artifact_id: str, task_id: str, lease_id: str,
                       sha256: str) -> bytes:
        """Fetch an artifact, refusing one that is oversized or does not match."""
        path = f"/runs/{run_id}/artifacts/{artifact_id}/download"
        headers = {"X-Task-Id": task_id, "X-Node-Id": self.node_id, "X-Lease-Id": lease_id}
        data = bytearray()
        try:
            async with self._http.stream("GET", path, headers=headers,
                                         timeout=60) as response:
                if not response.is_success:
                    await response.aread()
                    self._check(response, path)
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_ARTIFACT_BYTES:
                        raise CoordinatorError(f"{path}: artifact exceeds the size limit")
        except httpx.HTTPError as exc:
            raise CoordinatorError(f"{path}: {exc!r}") from exc
        if hashlib.sha256(data).hexdigest() != sha256:
            raise CoordinatorError(f"{path}: SHA-256 mismatch")
        return bytes(data)

    async def upload_lease(self, task_id: str, sha256: str) -> UploadLease:
        body = UploadLeaseRequest(node_id=self.node_id, sha256=sha256)
        return await self._post(f"/tasks/{task_id}/upload-lease", body, UploadLease)

    async def verdict(self, task_id: str, lease_id: str, verdict: Verdict,
                      reason: str = "", critique: str = "") -> Task:
        body = VerdictRequest(node_id=self.node_id, lease_id=lease_id, verdict=verdict,
                              reason=reason[:500], critique=critique[:8000])
        return await self._post(f"/tasks/{task_id}/verdict", body, Task)

    async def report_live(self, task_id: str, lease_id: str, pieces: int, seconds: float) -> None:
        path = f"/tasks/{task_id}/live"
        body = LiveReport(node_id=self.node_id, lease_id=lease_id, pieces=pieces, seconds=seconds)
        try:
            response = await self._http.post(path, json=body.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            raise CoordinatorError(f"{path}: {exc!r}") from exc
        self._check(response, path)

    async def report_usage(self, task_id: str, lease_id: str, usage: Usage) -> None:
        body = UsageReport(node_id=self.node_id, lease_id=lease_id, **usage.model_dump())
        path = f"/tasks/{task_id}/usage"
        try:
            response = await self._http.post(path, json=body.model_dump(mode="json", exclude_none=True))
        except httpx.HTTPError as exc:
            raise CoordinatorError(f"{path}: {exc!r}") from exc
        self._check(response, path)

    async def report_baseline(self, task_id: str, lease_id: str, report) -> None:
        """Optional, like usage: an older coordinator answers 404 and nothing is lost."""
        path = f"/tasks/{task_id}/baseline"
        try:
            response = await self._http.post(path, json=report.model_dump(mode="json"))
        except httpx.HTTPError as exc:
            raise CoordinatorError(f"{path}: {exc!r}") from exc
        if response.status_code != 404:
            self._check(response, path)

    async def reply(self, task_id: str, lease_id: str, text: str, model: str,
                    truncated: bool) -> Task:
        body = ReplyRequest(node_id=self.node_id, lease_id=lease_id, text=text[:200_000],
                            model=model, truncated=truncated or len(text) > 200_000)
        return await self._post(f"/tasks/{task_id}/reply", body, Task)

    async def listing(self, task_id: str, lease_id: str, sha: str, paths: list[str],
                      total: int, rules: str = "") -> Task:
        body = ListingReport(node_id=self.node_id, lease_id=lease_id, sha=sha, paths=paths,
                             total=total, **({"rules": rules} if rules else {}))
        return await self._post(f"/tasks/{task_id}/listing", body, Task)

    async def look(self, task_id: str, lease_id: str, results: str) -> Task:
        body = LookReport(node_id=self.node_id, lease_id=lease_id, results=results)
        return await self._post(f"/tasks/{task_id}/look", body, Task)

    async def desk(self, task_id: str, lease_id: str, results: str, state: DeskState | None = None) -> Task:
        body = DeskReport(node_id=self.node_id, lease_id=lease_id, results=results, state=state)
        return await self._post(f"/tasks/{task_id}/desk", body, Task)

    async def advance(self, task_id: str, lease_id: str, to_stage: Stage) -> Task:
        body = AdvanceRequest(node_id=self.node_id, lease_id=lease_id, to_stage=to_stage)
        return await self._post(f"/tasks/{task_id}/advance", body, Task)

    async def fail(self, task_id: str, lease_id: str, reason: str) -> Task:
        body = FailRequest(node_id=self.node_id, lease_id=lease_id, reason=reason[:500])
        return await self._post(f"/tasks/{task_id}/fail", body, Task)

    async def aclose(self) -> None:
        await self._http.aclose()

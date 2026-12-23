"""Entry point, run from the repository root: python -m publisher

Settings: COORDINATOR_URL, PUBLISHER_AUTH_TOKEN and PUBLISHER_REPOS_ROOT (or WORKER_REPOS_ROOT).
The GitHub token is GITHUB_PUBLISH_TOKEN, or typed in at the start and then kept only in memory.
--app: started by Publisher.exe (apps/publisher), which sends the same settings through the input.
"""

import getpass
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

import httpx

from coordinator.publish_models import PublisherJob, PublisherReply
from worker_node.paths import repo_folders

from .bare import BareCopy, PublishError
from .github import GitHub

log = logging.getLogger("publisher")
POLL_SECONDS = 5
STATE = Path(__file__).with_name("state")


class Publisher:
    def __init__(self, root: Path, token: str, github: GitHub, state: Path = STATE,
                 remote: str = "https://github.com/{}.git"):
        self.root, self.token, self.github, self.state, self.remote = root, token, github, state, remote

    def run(self, job: PublisherJob) -> dict:
        """Carry out one request. Doing it twice is harmless."""
        pr_url = None
        try:
            if job.root_path not in repo_folders(self.root):
                raise PublishError(f"no repo folder called {job.root_path} here")
            info = self.github.repo(job.github)
            if info["archived"]:
                raise PublishError("the repo is archived on GitHub")
            copy = BareCopy(self.state / (job.github.replace("/", "__").lower() + ".git"),
                            self.remote.format(job.github), self.token, job.default_branch)
            if job.kind == "check":
                copy.test_push()
                kind = "private" if info["private"] else "public"
                message = (f"Connected to {job.github} ({kind}). The token can read it and push branches. "
                           "Pull requests are tested when you publish one.")
            else:
                message, pr_url = self._publish(job, copy)
            return {"ok": True, "message": message, "pr_url": pr_url}
        except PublishError as exc:
            return {"ok": False, "message": self._clean(str(exc))}
        except Exception as exc:  # One bad job must not stop the program.
            log.error("job %s: %s", job.job_id, type(exc).__name__)
            return {"ok": False, "message": f"unexpected error: {type(exc).__name__}"}

    def _publish(self, job: PublisherJob, copy: BareCopy) -> tuple[str, str | None]:
        if not (job.source_branch and job.head_sha and job.branch):
            raise PublishError("the request is incomplete")
        copy.bring(self.root / job.root_path, job.source_branch, job.head_sha)
        count = copy.inspect(job.head_sha)
        copy.push(job.head_sha, job.branch)
        done = f"Pushed {count} commit(s) to {job.branch}."
        if not job.open_pr:
            return done, None
        try:
            return done + " Pull request is open.", self.github.draft_pr(
                job.github, job.branch, job.default_branch, job.title, job.body)
        except PublishError as exc:
            raise PublishError(f"{done} But no pull request was opened: {exc}") from exc

    def _clean(self, text: str) -> str:
        return text.replace(self.token, "[token]")[:500]


def poll(http: httpx.Client, publisher: Publisher) -> bool:
    """Ask for one job and do it. True if there was one."""
    reply = http.post("/publisher/claim", json={"folders": repo_folders(publisher.root)})
    reply.raise_for_status()
    job = PublisherReply.model_validate_json(reply.content).job
    if job is None:
        return False
    log.info("%s %s", job.kind, job.github)
    result = publisher.run(job)
    log.info("%s: %s", "done" if result["ok"] else "failed", result["message"])
    for attempt in range(5):  # The work is done; only the news about it may be repeated.
        try:
            http.post(f"/publisher/jobs/{job.job_id}/result", json=result)
            break
        except httpx.HTTPError:
            time.sleep(2 * attempt + 1)
    return True


def _settings() -> dict:
    url, own = (os.environ.get(n, "").strip() for n in ("COORDINATOR_URL", "PUBLISHER_AUTH_TOKEN"))
    root = (os.environ.get("PUBLISHER_REPOS_ROOT") or os.environ.get("WORKER_REPOS_ROOT") or "").strip()
    if not (url and own and root and Path(root).is_dir()):
        sys.exit("Set COORDINATOR_URL, PUBLISHER_AUTH_TOKEN and PUBLISHER_REPOS_ROOT (an existing folder).")
    token = os.environ.get("GITHUB_PUBLISH_TOKEN", "").strip() or getpass.getpass("GitHub token (not shown): ").strip()
    return {"url": url, "own": own, "root": root, "token": token, "state": STATE}


def _app_settings(stop: threading.Event) -> dict:
    """One JSON line from Publisher.exe, so no token is in a command line or the environment.
    When its window closes, this input ends: finish the request at hand, then stop."""
    settings = json.loads(sys.stdin.buffer.readline().decode("utf-8-sig"))

    def wait_for_window():
        while os.read(0, 1024):  # Not sys.stdin: Python crashes if it exits during such a read.
            pass
        stop.set()

    threading.Thread(target=wait_for_window, daemon=True).start()
    return settings


def serve(settings: dict, stop: threading.Event) -> None:
    if not settings["token"]:
        sys.exit("No GitHub token given.")
    publisher = Publisher(Path(settings["root"]).resolve(), settings["token"], GitHub(settings["token"]),
                          Path(settings["state"]))
    log.info("Ready. Repos: %s.", ", ".join(repo_folders(publisher.root)) or "none found")
    with httpx.Client(base_url=settings["url"], headers={"Authorization": f"Bearer {settings['own']}"},
                      timeout=15, trust_env=False) as http:
        while not stop.is_set():
            try:
                if poll(http, publisher):
                    continue
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401, 403):
                    sys.exit("The coordinator rejected the publisher token (PUBLISHER_AUTH_TOKEN).")
                log.warning("coordinator answered %s", exc.response.status_code)
            except httpx.HTTPError as exc:
                log.warning("cannot reach the coordinator (%s), trying again", type(exc).__name__)
            stop.wait(POLL_SECONDS)


def main(args: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = threading.Event()
    serve(_app_settings(stop) if args == ["--app"] else _settings(), stop)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except KeyboardInterrupt:
        pass

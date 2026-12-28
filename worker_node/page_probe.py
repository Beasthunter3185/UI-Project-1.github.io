"""Opens one address in a browser, does a few steps, and writes down what is there. Started by apps.py with the Python of an
environment that has Playwright; it imports nothing of this project. Arguments: a JSON file with the job, one for the result."""

import base64
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

STEP_MS = 5000
CONTROLS = """() => [...document.querySelectorAll('a[href],button,input,select,textarea,[role=button]')].filter(e => e.getClientRects().length).slice(0, 60).map(e => {
  const name = (e.labels && e.labels[0] && e.labels[0].innerText || e.getAttribute('aria-label') || e.innerText || e.placeholder || e.name || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
  return `${e.tagName === 'A' ? 'link' : e.tagName === 'BUTTON' || e.getAttribute('role') === 'button' ? 'button' : 'field'}: ${name}`; })"""


def main(ask: str, answer: str) -> None:
    job = json.loads(Path(ask).read_text(encoding="utf-8"))
    home = urlsplit(job["address"])
    errors, blocked, steps = [], [], []

    def own(url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme in ("data", "blob", "about") or (parts.hostname in ("localhost", "127.0.0.1", "::1") and parts.port == home.port)

    def gate(route) -> None:
        if own(route.request.url):
            return route.continue_()
        blocked.append((urlsplit(route.request.url).hostname or "?")[:100])
        return route.abort()

    def socket_gate(ws) -> None:
        if own(ws.url):
            ws.connect_to_server()
        else:
            blocked.append((urlsplit(ws.url).hostname or "?")[:100])
            ws.close()

    def note(text: str) -> None:
        if len(errors) < 50:
            errors.append(" ".join(text.split())[:400])

    def do(page, step: str) -> None:
        kind, _, rest = step.partition(" ")
        if kind == "open":
            page.goto(job["address"] + rest, timeout=15000)
        elif kind == "click":
            found = page.get_by_role("button", name=rest).or_(page.get_by_role("link", name=rest))
            (found if found.count() else page.get_by_text(rest)).first.click(timeout=STEP_MS)
        elif kind == "fill":
            label, _, text = rest.partition(": ")
            found = page.get_by_label(label).or_(page.get_by_placeholder(label))
            (found if found.count() else page.locator(f"[name={json.dumps(label)}]")).first.fill(text, timeout=STEP_MS)
        else:
            page.keyboard.press(rest)
        page.wait_for_timeout(400)

    with sync_playwright() as p:
        # Names of other computers do not exist for this browser, whatever a page tries.
        options = {"args": ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1", "--no-proxy-server"]}
        if program := os.environ.get("AGENT_BROWSER_PROGRAM"):
            options["executable_path"] = program
        elif sys.platform == "win32":
            options["channel"] = "msedge"  # Every Windows has it, so nothing more is downloaded.
        browser = p.chromium.launch(**options)
        size = {"width": 390, "height": 844} if job["phone"] else {"width": 1280, "height": 800}
        page = browser.new_context(viewport=size, service_workers="block", accept_downloads=False).new_page()
        page.context.route("**/*", gate)
        page.context.route_web_socket("**/*", socket_gate)
        page.on("pageerror", lambda e: note(str(e)))
        page.on("console", lambda m: note(m.text) if m.type == "error" and "ERR_FAILED" not in m.text else None)
        page.on("response", lambda r: note(f"{r.status} for {urlsplit(r.url).path}") if r.status >= 400 else None)
        page.on("dialog", lambda d: d.dismiss())
        wanted = job["steps"] if job["steps"][:1] and job["steps"][0].startswith("open ") else ["open /", *job["steps"]]
        for step in wanted:
            try:
                do(page, step)
                steps.append(f"{step}: done")
            except Error as exc:
                steps.append(f"{step}: did not work ({str(exc).splitlines()[0][:200]})")
                break
        try:
            page.wait_for_load_state("networkidle", timeout=4000)
        except Error:
            pass  # A page that keeps talking to its server is fine.
        at = urlsplit(page.url)
        result = {"title": page.title()[:200], "at": at.path[:300] or "/", "steps": steps, "errors": errors, "blocked": list(dict.fromkeys(blocked)),
                  "controls": page.evaluate(CONTROLS), "text": page.inner_text("body")[:6000],
                  "shot": base64.b64encode(page.screenshot(type="jpeg", quality=60)).decode()}
        browser.close()
    Path(answer).write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

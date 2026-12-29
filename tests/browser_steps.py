"""Walks through the real dashboard in a real browser, for test_dashboard_browser.py. Runs in a Python with Playwright and prints JSON.

browser_steps.py ADDRESS PORT_FILE    It presses what an operator would press; the test then asks the coordinator what really happened."""
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

TABS = ["stage", "nodes", "dag", "ask", "build", "alerts", "settings"]
NASTY = "Greeting <img src=x onerror=\"window.hit=1\"> page"
found = {"errors": [], "tabs": {}, "wide": {}}


def main(address: str) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("AGENT_BROWSER_PROGRAM") or None)
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        page.on("pageerror", lambda e: found["errors"].append(f"script: {e}"))
        page.on("response", lambda r: r.status >= 400 and "/api/" not in r.url and found["errors"].append(f"{r.status} {r.url}"))
        page.on("dialog", lambda d: d.accept())
        page.set_default_timeout(8_000)
        page.goto(address)
        page.wait_for_function("App.loaded")
        page.click("#t-build")
        page.evaluate("document.querySelector('#start').click()")  # Before the repos have arrived.
        found["early"] = page.inner_text("#buildErr")
        for tab in TABS:
            page.click(f"#t-{tab}")
            page.wait_for_selector(f"#p-{tab}", state="visible")
            found["tabs"][tab] = {"shown": page.locator("[role=tabpanel]:visible").count(), "text": len(page.inner_text(f"#p-{tab}"))}

        page.click("#t-build")
        page.wait_for_selector("#buildModels select", state="attached")
        page.click("#start")  # With nothing written.
        found["empty"] = page.inner_text("#buildErr")
        page.fill("#topic", NASTY)
        page.click("#start")
        page.wait_for_selector("#p-stage", state="visible")
        page.click("#t-dag")
        page.wait_for_selector("#runList >> text=Greeting")
        page.wait_for_function("document.querySelector('#timeline').innerText.length > 20")
        found["timeline"] = page.inner_text("#timeline")
        found["list"], found["hit"] = page.inner_text("#runList"), page.evaluate("window.hit || 0")

        page.click("#t-alerts")
        page.click("#needs >> text=Approve >> nth=-1")
        page.wait_for_function("!document.querySelector('#needs').innerText.includes('Approve or reject')")

        page.click("#t-nodes")
        page.click("text=Turn compute off")
        page.wait_for_selector("text=Turn compute on")

        page.click("#t-settings")
        for number in range(page.locator("#p-settings > .list > details").count()):
            page.locator("#p-settings > .list > details").nth(number).evaluate("d => { d.open = true; }")
        page.wait_for_timeout(500)
        page.set_viewport_size({"width": 375, "height": 800})
        found["cut_off"] = page.evaluate("App.staleSince")
        for tab in TABS:
            page.click(f"#t-{tab}")
            page.wait_for_timeout(100)
            found["wide"][tab] = page.evaluate("document.documentElement.scrollWidth")
        print(json.dumps(found), flush=True)

        sys.stdin.readline()  # The test has stopped the coordinator now.
        page.click("#t-stage")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not page.evaluate("!!App.staleSince"):
            page.wait_for_timeout(200)
        page.wait_for_timeout(300)
        print(json.dumps({"stale": page.inner_text("body")[:3000]}), flush=True)
        browser.close()


main(sys.argv[1])

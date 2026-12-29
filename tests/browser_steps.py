"""Walks through the real dashboard in a real browser, for test_dashboard_browser.py. Runs in a Python with Playwright and prints JSON.

browser_steps.py ADDRESS PORT_FILE    It presses what an operator would press; the test then asks the coordinator what really happened."""
import json
import os
import sys
import time
import zipfile

from playwright.sync_api import sync_playwright

TABS = ["stage", "nodes", "dag", "ask", "build", "alerts", "settings"]
NASTY = "Greeting <img src=x onerror=\"window.hit=1\"> page"
found = {"errors": [], "tabs": {}, "wide": {}, "asked": []}
say = {"yes": True, "text": None}  # What the next question of the page is answered with.


def answer(dialog) -> None:
    found["asked"].append(dialog.message)
    dialog.accept(say["text"] or "") if say["yes"] else dialog.dismiss()


def runs(page) -> None:
    """A finished run gives its code, a stopped one says what to do."""
    page.click("#t-dag")
    page.click("#runList button.pick >> text=Finished work")
    page.wait_for_selector("#codeBox >> text=app/main.py")
    page.wait_for_selector("#codeBox >> text=Download .zip")
    with page.expect_download() as saved:
        page.click("#codeBox >> text=Download .zip")
    with zipfile.ZipFile(saved.value.path()) as packed:
        found["zip"] = {n: packed.read(n).decode() for n in packed.namelist()}
    found["finished"] = {"next": page.locator("#runList button.pick", has_text="Finished work").inner_text(), "unblock": page.is_visible("#unblock")}
    page.click("#runList button.pick >> text=Stopped work")
    page.wait_for_selector("#codeBox >> text=Available when every review has passed.")
    page.wait_for_selector("#unblock", state="visible")
    page.wait_for_selector("#runDetail >> text=It greets nobody")  # The reviewer's reason.
    found["stopped"] = {"next": page.locator("#runList button.pick", has_text="Stopped work").inner_text(), "code": page.inner_text("#codeBox")}

    # Opened while the page is still loading the other run, as on a slow connection: the tap must not be lost.
    page.evaluate("() => { window.fast = api; api = async (path, ...more) => { const got = await fast(path, ...more); "
                  "if (path.endsWith('/loop-schema')) await new Promise((r) => setTimeout(r, 700)); return got; }; }")
    page.evaluate("void refreshAll()")
    page.wait_for_timeout(300)
    page.click("#runList button.pick >> text=Finished work")
    page.wait_for_timeout(2500)
    found["tapped"] = page.inner_text("#barTopic")
    page.evaluate("() => { api = window.fast; }")


def plans(page) -> None:
    """What is typed into a plan stays until it is saved or given up on purpose."""
    goal = page.locator("#planDraft label", has_text="Goal").locator("textarea").first
    poll = lambda: page.evaluate("loadPlan()")  # noqa: E731
    page.click("#t-build")
    page.click("#planList >> text=First plan")
    page.wait_for_selector("#planDraft >> text=Goal")
    found["plan"] = {"goal": goal.input_value(), "version": page.inner_text("#planVersion")}
    goal.fill("Typed by hand")
    poll()
    found["plan"]["after_poll"] = goal.input_value()
    say["yes"] = False  # Three ways to lose it, and "no" to each.
    page.click("summary >> text=Versions")
    page.click("[aria-label='Bring back version 1']")
    page.click("#planArchive")
    page.click("#planBack")
    page.wait_for_timeout(200)
    found["plan"]["after_no"] = goal.input_value()
    page.reload()
    page.wait_for_function("App.loaded")
    page.click("#t-build")
    page.wait_for_selector("#planDraft >> text=Goal")
    found["plan"]["after_reload"] = goal.input_value()
    say["yes"] = True
    page.click("summary >> text=Versions")
    page.click("[aria-label='Look at version 1']")
    page.wait_for_selector("#p-build .card >> text=Goal one")
    page.click("[aria-label='Bring back version 1']")
    page.wait_for_function("document.querySelector('#planVersion').innerText.includes('version 3')")
    found["plan"]["brought_back"] = goal.input_value()
    say["text"] = "Renamed plan"
    page.click("#planOpen >> text=Rename")
    page.wait_for_function("document.querySelector('#planName').innerText === 'Renamed plan'")
    page.click("#planArchive")
    page.wait_for_selector("#planHome", state="visible")
    page.wait_for_function("!document.querySelector('#planList').innerText.includes('Renamed plan')")
    page.click("summary >> text=Archived plans")
    page.click("[aria-label='Restore: Renamed plan']")
    page.wait_for_selector("#planList >> text=Renamed plan")
    page.click("#planList >> text=Second plan")
    page.wait_for_function("document.querySelector('#planName').innerText === 'Second plan'")
    found["plan"]["other"] = goal.input_value()
    page.click("#planBack")


def bug(page) -> None:
    """The tick that asks for a test first is saved with the part, and the card says what it means."""
    tick = page.locator("#planDraft label", has_text="Fixes a bug").locator("input")
    page.click("#planList >> text=Bug plan")
    page.wait_for_selector("#planDraft >> text=Fixes a bug")
    before = tick.is_checked()
    tick.check()
    page.click("#p-build button >> text=Save changes")
    page.wait_for_function("document.querySelector('#planVersion').innerText.includes('version 2')")
    found["bug"] = [before, tick.is_checked()]
    page.click("summary >> text=Versions")
    page.click("[aria-label='Look at version 2']")
    page.wait_for_selector("#p-build .card >> text=in two steps")
    found["bug_card"] = page.inner_text("#p-build")
    if os.environ.get("SHOT"):
        page.screenshot(path=os.environ["SHOT"], full_page=True)
    page.click("#planBack")


def main(address: str) -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("AGENT_BROWSER_PROGRAM") or None)
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        page.on("pageerror", lambda e: found["errors"].append(f"script: {e}"))
        page.on("response", lambda r: r.status >= 400 and "/api/" not in r.url and found["errors"].append(f"{r.status} {r.url}"))
        page.on("dialog", answer)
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

        runs(page)
        plans(page)
        bug(page)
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

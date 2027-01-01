"""Fixtures for the tests: the app with fakes, and the page in a browser.

When a browser test fails, what the page was showing is saved in tests/failures/.
"""

import json
import random
import re
import sys
import threading
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # for the app's modules
from fakes import WAIT_MS, World

FAILURES = Path(__file__).resolve().parent / "failures"
REPORT = pytest.StashKey()  # how a test went, for its fixtures
SAVED = pytest.StashKey()  # the files saved in this run


def pytest_configure(config):
    config.stash[SAVED] = []


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.when == "call":
        item.stash[REPORT] = report
    return report


def pytest_terminal_summary(terminalreporter, config):
    for path in config.stash[SAVED]:
        terminalreporter.write_line(f"Page when the test failed: {path} (and .png)")


@pytest.fixture
def world(tmp_path):
    random.seed(1)
    world = World(tmp_path)
    # 1. e4 e5 is the only line with a reply; f3 is bad and h4 isn't listed.
    world.scores.add("", 40, {"e2e4": 20, "d2d4": 18, "g1f3": 15, "b1c3": -5, "f2f3": -60})
    world.scores.add("e2e4", 40, {"e7e5": 20, "c7c5": 30, "a7a6": 80})
    world.scores.add("e2e4 e7e5", 40, {"g1f3": 20, "b1c3": 10, "d1h5": -30})
    world.popularity.add("e2e4", {"e7e5": 200})
    world.config["opponent"]["popular_share"] = 1
    return world


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(timeout=10_000)
        yield browser
        browser.close()


class Page:
    def __init__(self, page):
        self.page = page

    def settle(self, ply):
        self.page.wait_for_function("n => ply === n && position !== null", arg=ply)
        self.page.evaluate("logged")  # waits until the history is saved

    def drag(self, start, end):
        points = []
        for square in (start, end):
            box = self.page.locator(f"#board .square-{square}").bounding_box()
            points.append((box["x"] + box["width"] / 2, box["y"] + box["height"] / 2))
        self.page.mouse.move(*points[0])
        self.page.mouse.down()
        self.page.mouse.move(*points[1], steps=3)
        self.page.mouse.up()

    def play(self, *moves):
        """Play moves for both sides, with "Choose opponent move" on."""
        for uci in moves:
            ply = self.page.evaluate("ply")
            self.drag(uci[:2], uci[2:])
            self.settle(ply + 1)

    def wait_text(self, selector, text):
        self.page.wait_for_function(
            "([s, t]) => document.querySelector(s).textContent.includes(t)", arg=[selector, text])

    def moves(self):
        return self.page.evaluate("moves.slice(0, ply)")


class RequestLog:
    """When the page's requests to the server started and ended."""

    def __init__(self, page):
        self.start, self.lines = time.monotonic(), []
        page.on("request", lambda request: self.add("sent", request))
        page.on("requestfinished", lambda request: self.add("answered", request))
        page.on("requestfailed", lambda request: self.add("failed", request))

    def add(self, what, request):
        if "/api/" in request.url:
            path = request.url[request.url.index("/api/"):]
            data = f" {request.post_data}" if what == "sent" and request.post_data else ""
            self.lines.append(f"{self.seconds()} {what} {path}{data}")

    def seconds(self):
        return f"{time.monotonic() - self.start:7.3f}s"


def save_failure(folder, node, page, log, errors):
    """Save what tells a missed drag (the move isn't in `moves`) from a slow reply
    (it is, but `position` is null). Returns the path of the text file."""
    folder.mkdir(exist_ok=True)
    name = re.sub(r"\W+", "_", node.name)[:80]
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.txt"
    saved_at = log.seconds()
    try:
        state = page.evaluate("""() => ({moves, ply, position, scoring,
            text: document.body.innerText})""")
        text = state.pop("text")
        page.screenshot(path=path.with_suffix(".png"))
    except Exception as error:  # the test's own failure matters more
        state, text = {"could not read the page": str(error)}, ""
    report = node.stash.get(REPORT, None)
    parts = {
        "Page state": "\n".join(f"{k}: {json.dumps(v)}" for k, v in state.items()),
        "Errors on the page": "\n".join(errors) or "none",
        f"Requests (this was saved at {saved_at.strip()})": "\n".join(log.lines),
        "Text on the page": text,
        "Failure": report.longreprtext if report else "while setting up the test"}
    path.write_text(node.nodeid + "\n" + "".join(
        f"\n## {title}\n\n{body}\n" for title, body in parts.items()))
    return path


@pytest.fixture
def ui(browser, world, request):
    server = make_server("127.0.0.1", 0, world.app, threaded=True)
    # Check often whether to stop, so that shutdown() is quick.
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    page = browser.new_page()
    page.set_default_timeout(WAIT_MS)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    log = RequestLog(page)
    try:
        page.goto(f"http://127.0.0.1:{server.server_port}")
        ui = Page(page)
        ui.log = log
        ui.settle(0)
        yield ui
    finally:
        report = request.node.stash.get(REPORT, None)
        if errors or not (report and report.passed):
            path = save_failure(FAILURES, request.node, page, log, errors)
            request.config.stash[SAVED].append(path)
        page.close()
        server.shutdown()
    assert errors == []


@pytest.fixture
def choosing(ui):
    ui.page.check("#choose")
    ui.settle(0)
    return ui

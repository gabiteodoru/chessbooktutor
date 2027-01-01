"""Fixtures for the tests: the app with fakes, and the page in a browser."""

import random
import sys
import threading
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # for the app's modules
from fakes import WAIT_MS, World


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


@pytest.fixture
def ui(browser, world):
    server = make_server("127.0.0.1", 0, world.app, threaded=True)
    # Check often whether to stop, so that shutdown() is quick.
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    page = browser.new_page()
    page.set_default_timeout(WAIT_MS)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"http://127.0.0.1:{server.server_port}")
    ui = Page(page)
    ui.settle(0)
    yield ui
    page.close()
    server.shutdown()
    assert errors == []


@pytest.fixture
def choosing(ui):
    ui.page.check("#choose")
    ui.settle(0)
    return ui

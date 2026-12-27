# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "flask", "requests", "python-dotenv", "pytest", "playwright"]
# ///
"""Browser tests for the drill app.

Run with: uv run tests/test_drill.py
First time only: uv run --with playwright playwright install chromium-headless-shell

Lichess is faked and the cache is a temporary file, so these never use the
network or change your data. They do use the real white.csv and black.csv.
"""

import sys
import threading
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drill
import lichess_api

WAIT_MS = 2000  # upper limit; waits end as soon as the page is ready


class FakeResponse:
    def __init__(self, status, cp=0):
        self.status_code, self.cp, self.text = status, cp, ""

    def raise_for_status(self):
        pass

    def json(self):
        return {"depth": 30, "pvs": [{"moves": "a2a3", "cp": self.cp}]}


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(timeout=10_000)
        yield browser
        browser.close()


@pytest.fixture
def lichess(monkeypatch, tmp_path):
    """Fake Lichess: set .response to choose what it answers."""
    class Fake:
        response = FakeResponse(200, cp=-50)
        calls = 0

        def get(self, *args, **kwargs):
            self.calls += 1
            return self.response

    fake = Fake()
    fake.cache_file = tmp_path / "cache.jsonl"
    monkeypatch.setattr(lichess_api, "CACHE", fake.cache_file)
    monkeypatch.setattr(drill.lichess, "session", fake)
    monkeypatch.setattr(drill.lichess, "cache", {})
    monkeypatch.setitem(drill.CONFIG, "reply_delay_ms", 0)
    monkeypatch.setitem(drill.CONFIG, "color", "white")
    monkeypatch.setitem(drill.CONFIG, "opponent", "choose")
    monkeypatch.setitem(drill.CONFIG, "show_correct_move", False)
    return fake


class Page:
    def __init__(self, page):
        self.page = page

    def settle(self, ply):
        self.page.wait_for_function(
            "n => ply === n && position !== null && score !== null", arg=ply)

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
        for uci in moves:
            ply = self.page.evaluate("ply")
            self.drag(uci[:2], uci[2:])
            self.settle(ply + 1)

    def text(self, selector):
        return self.page.inner_text(selector)

    def moves(self):
        return self.page.evaluate("moves.slice(0, ply)")


@pytest.fixture
def ui(browser, lichess):
    server = make_server("127.0.0.1", 0, drill.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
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


def test_illegal_move_is_rejected(ui):
    ui.drag("e2", "e5")
    assert ui.moves() == []


def test_wrong_move_is_scored_and_saved(ui, lichess):
    ui.play("e2e4")
    ui.play("e7e5")
    lichess.response = FakeResponse(200, cp=-80)
    ui.play("d1h5")
    assert ui.text("#score") == "-0.80"
    assert "Not the book move." in ui.text("#status")
    assert "Nf3" not in ui.text("#status")  # hidden unless asked for
    saved = lichess.cache_file.read_text()
    assert "4p2Q" in saved
    calls = lichess.calls
    ui.page.click("#prev")
    ui.settle(2)
    ui.page.click("#next")
    ui.settle(3)
    assert lichess.calls == calls  # came from the cache


@pytest.mark.parametrize("cp, expected", [
    (30, "It's 0.10 worse."), (20, "It scores the same."), (15, "It's 0.05 better.")])
@pytest.mark.parametrize("reply, verdict", [
    ("e7e6", "Also good, but not the book move."), ("a7a6", "Not the book move.")])
def test_difference_from_book_move_as_black(ui, lichess, reply, verdict, cp, expected):
    after_e5 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq -"
    drill.lichess.cache[lichess_api.cache_key("eval", {"multiPv": 1}, after_e5)] = (
        FakeResponse(200, cp=20).json())
    ui.page.check("input[value=black]")
    ui.settle(0)
    ui.play("e2e4")
    lichess.response = FakeResponse(200, cp=cp)
    ui.play(reply)
    assert f"{verdict} {expected}" in ui.text("#status")


def test_missing_score(ui, lichess):
    lichess.response = FakeResponse(404)
    ui.play("h2h4")
    assert ui.text("#score") == "No score"


def test_rate_limit_is_reported_without_waiting(ui, lichess):
    lichess.response = FakeResponse(429)
    ui.play("h2h4")
    assert "Rate limited" in ui.text("#depth")


def test_correct_move_arrow(ui):
    arrow = ui.page.locator("#overlay .arrow.correct")
    assert arrow.count() == 0
    ui.page.check("#show-correct")
    assert arrow.count() == 1
    line = arrow.locator("line")
    assert [line.get_attribute(a) for a in ("x1", "y1", "x2")] == ["4.5", "6.5", "4.5"]
    # The overlay has to sit exactly on the squares.
    square = ui.page.locator("#board .square-a8").bounding_box()
    overlay = ui.page.locator("#overlay").bounding_box()
    assert abs(square["x"] - overlay["x"]) < 1 and abs(square["y"] - overlay["y"]) < 1
    assert abs(square["width"] * 8 - overlay["width"]) < 1


def test_choose_opponent_move_from_arrows(ui):
    # Save a score for one reply only. It should come first; the rest show "?".
    after_e5 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq -"
    drill.lichess.cache[lichess_api.cache_key("eval", {"multiPv": 1}, after_e5)] = (
        FakeResponse(200, cp=22).json())
    ui.play("e2e4")
    labels = ui.page.locator("#overlay .label")
    assert labels.count() == len(drill.books["white"].theirs[
        "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq -"])
    texts = labels.locator("text").all_text_contents()
    assert texts[0] == "+0.22" and set(texts[1:]) == {"?"}
    assert ui.text("#options button >> nth=0") == "e5 +0.22"
    labels.first.click()
    ui.settle(2)
    assert ui.moves() == ["e2e4", "e7e5"]


def test_random_opponent_and_takeback(ui):
    ui.page.uncheck("#choose")
    ui.settle(0)
    ui.drag("e2", "e4")
    ui.settle(2)
    played = ui.moves()
    options = drill.books["white"].theirs[
        "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq -"]
    assert played[1] in [move.uci() for move in options]
    ui.page.click("#prev")  # undoes the reply and your move
    ui.settle(0)
    ui.page.click("#next")
    ui.settle(2)
    assert ui.moves() == played


def test_takeback_outside_the_book_goes_one_move(ui):
    ui.page.uncheck("#choose")
    ui.settle(0)
    ui.play("h2h4", "e7e5")  # not the book move, so you move for both sides
    for button, ply in [("#prev", 1), ("#prev", 0), ("#next", 1), ("#next", 2)]:
        ui.page.click(button)
        ui.settle(ply)
    assert ui.moves() == ["h2h4", "e7e5"]


def test_input_is_ignored_until_the_computer_replies(ui):
    ui.page.uncheck("#choose")
    ui.settle(0)
    ui.page.evaluate("replyDelay = 300")
    ui.drag("e2", "e4")
    ui.page.wait_for_function("ply === 1 && position !== null")
    assert ui.page.is_enabled("#prev")
    ui.page.keyboard.press("ArrowLeft")
    ui.drag("h7", "h5")
    assert ui.moves() == ["e2e4"]
    ui.settle(2)


def test_redo_without_a_reply_lets_the_computer_move(ui):
    ui.play("e2e4")
    ui.page.click("#prev")
    ui.settle(0)
    ui.page.uncheck("#choose")
    ui.settle(0)
    ui.page.click("#next")
    ui.settle(2)


def test_random_opponent_opens_when_you_play_black(ui):
    ui.page.uncheck("#choose")
    ui.page.check("input[value=black]")
    ui.settle(1)
    assert ui.page.is_disabled("#prev")


def test_arrow_keys_step_even_after_clicking_a_color(ui):
    ui.play("e2e4")
    ui.page.click("input[value=white]")  # already selected, but now has focus
    ui.page.keyboard.press("ArrowLeft")
    ui.settle(0)
    assert ui.page.is_checked("input[value=white]")
    ui.page.keyboard.press("ArrowRight")
    ui.settle(1)


def test_copy_moves(ui):
    assert ui.page.is_disabled("#copy")
    ui.page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    ui.play("e2e4", "e7e5", "g1f3", "g8f6", "f3e5")
    ui.page.click("#copy")
    ui.page.wait_for_function("document.getElementById('copy').textContent === 'Copied'")
    read = "navigator.clipboard.readText()"
    assert ui.page.evaluate(read) == "1. e4 e5 2. Nf3 Nf6 3. Nxe5"
    ui.page.click("#prev")  # taken-back moves aren't copied
    ui.settle(4)
    ui.page.click("#copy")
    ui.page.wait_for_function(f"async () => await {read} === '1. e4 e5 2. Nf3 Nf6'")


def test_castling_moves_the_rook(ui):
    ui.play("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5", "e1g1")
    ui.page.wait_for_function("board.position().f1 === 'wR' && board.position().g1 === 'wK'")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider", *sys.argv[1:]]))

# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "flask", "numpy", "requests", "python-dotenv", "playwright"]
# ///
"""Play a line in the real app, to see what the fakes in fakes.py can't show.

Run with: uv run tests/play_real_line.py [--moves "e4 e5 ..."] [--ask] [--screenshot app.png]

It uses the real saved scores and Stockfish, but starts with an empty history and
live cache, which are temporary, and doesn't ask Lichess for anything. You play
Black. It prints how long each of White's moves took to get a delta, then the
verdicts on yours. Close the drill app first, or its searches will slow this down.
"""

import argparse
import json
import logging
import sys
import tempfile
import threading
import time
import tomllib
from pathlib import Path

import chess
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drill
from history import History
from judging import Judge
from opponent import Explorer, Opponent
from position_index import HERE, Popularity, Scores
from saved_scores import LiveCache
from stockfish import Stockfish

# White plays oddly, so that saved scores run out.
LINE = "e4 e5 d3 Nc6 Nf3 d6 h4 Nf6 a4 Be7 Na3 O-O Rh3"
WAIT_MS = 60_000


def play(page, moves):
    page.wait_for_function("ply === 0 && position !== null")
    for at, uci in enumerate(moves, 1):
        page.evaluate("uci => play(uci)", uci)
        page.wait_for_function("n => ply === n && position !== null", arg=at)
        if at % 2:
            start = time.monotonic()
            page.wait_for_function("theirs?.done")
            print(f"{time.monotonic() - start:5.1f}s  {page.inner_text('#last-move')}")
    page.wait_for_function("checks.every(check => check?.state !== 'checking')")
    for name, check in page.evaluate("checks.map((check, at) => [moveName(at), check])"):
        if check:
            print(f"{name}: {check['delta']} behind, {check['source']} depth {check['depth']}")


def ask(page):
    """Click the buttons that ask Stockfish."""
    def click(selector, until):
        label, start = page.inner_text(selector), time.monotonic()
        page.click(selector)
        page.wait_for_function(until)
        print(f"{time.monotonic() - start:5.1f}s  {label}: {page.inner_text('#last-move')} "
              f"{page.inner_text('#options')!r} {page.inner_text('#turn')}")

    page.wait_for_function("isMine(ply) ? theirs?.done : options.length")
    if page.locator("#last-move button").count():
        click("#last-move button", "theirs.done")
    if page.is_enabled("#ask"):
        click("#ask", "best?.done")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--moves", default=LINE)
    parser.add_argument("--ask", action="store_true", help="click the \"Ask\" buttons at the end")
    parser.add_argument("--screenshot", help="where to save a picture of the end")
    args = parser.parse_args()
    board = chess.Board()
    moves = [board.push_san(san).uci() for san in args.moves.split()]

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    config = tomllib.loads((HERE / "drill_config.toml").read_text())
    config |= {"color": "black", "choose": True}
    typical = json.loads((HERE / "typical_player.json").read_text())
    stockfish = Stockfish(config["stockfish"])
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as p:
        folder = Path(folder)
        live, history = LiveCache(folder / "live.jsonl"), History(folder / "history.jsonl")
        judge = Judge(config, Scores(), live, history, stockfish)
        explorer = Explorer(config, live)
        explorer.moves = lambda board: None
        opponent = Opponent(config, judge, Popularity(), explorer)
        app = drill.create_app(config, judge, opponent, history, typical, folder / "settings.json")
        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            page = p.chromium.launch().new_page(viewport={"width": 1200, "height": 900})
            page.set_default_timeout(WAIT_MS)
            page.on("pageerror", lambda error: print(f"Error on the page: {error}"))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            play(page, moves)
            if args.ask:
                ask(page)
            if args.screenshot:
                page.screenshot(path=args.screenshot)
        finally:
            server.shutdown()
            stockfish.close()


if __name__ == "__main__":
    main()

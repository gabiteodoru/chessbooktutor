# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "flask", "requests", "python-dotenv"]
# ///
"""Practise the opening book on a board in your browser.

Run with: uv run drill.py, then open the address it prints.
Settings are in drill_config.toml. Reads white.csv and black.csv. Scores that
aren't in cache.jsonl yet are fetched from Lichess and added to it.
"""

import csv
import threading
import tomllib

import chess
import requests
from flask import Flask, jsonify, request

from lichess_api import HERE, Lichess, cache_key, centipawns

CONFIG = tomllib.loads((HERE / "drill_config.toml").read_text())

app = Flask(__name__)
# One attempt: when rate limited, report it instead of making the page wait.
lichess = Lichess(attempts=1)
lichess_lock = threading.Lock()  # Flask is threaded; the cache file isn't


class Book:
    """One side's book, indexed by position so transpositions match."""

    def __init__(self, name):
        self.color = chess.WHITE if name == "white" else chess.BLACK
        self.mine = {}  # position -> (book move, also-good moves)
        self.theirs = {}  # position -> set of the opponent's moves
        with (HERE / f"{name}.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            line = row["moves"].split()
            board = chess.Board()
            for san in line[:-1]:
                board.push_san(san)
            if line:
                move = board.parse_san(line[-1])
                self.theirs.setdefault(board.epd(), set()).add(move)
                board.push(move)
            self.mine[board.epd()] = (
                board.parse_san(row["reply"]),
                [board.parse_san(san) for san in row["also_good"].split()])


books = {name: Book(name) for name in ("white", "black")}


def evaluate(board):
    """Best saved analysis line for a position, as (pv, depth), or None."""
    with lichess_lock:
        data = lichess.evals(board, 1)
    return (data["pvs"][0], data["depth"]) if data else None


def score_text(pv):
    return f"#{pv['mate']}" if "mate" in pv else f"{pv['cp'] / 100:+.2f}"


def opponent_options(board, moves):
    """The opponent's book moves with White's score after each, their best first.

    Uses only saved scores, which the builder normally has for every book move,
    so the arrows never wait for Lichess. The score is None if it isn't saved.
    """
    options = []
    for move in moves:
        child = board.copy()
        child.push(move)
        data = lichess.cache.get(cache_key("eval", {"multiPv": 1}, child.epd()))
        pv = data["pvs"][0] if data else None
        options.append((pv, {"uci": move.uci(), "san": board.san(move),
                             "score": score_text(pv) if pv else None}))
    sign = 1 if board.turn == chess.WHITE else -1
    options.sort(key=lambda o: (o[0] is None, -sign * centipawns(o[0]) if o[0] else 0,
                                o[1]["uci"]))
    return [option for _, option in options]


def read_request():
    """Return (book, board before the last move or None, board)."""
    body = request.get_json()
    board, before = chess.Board(), None
    for uci in body["moves"]:
        before = board.copy()
        board.push(board.parse_uci(uci))
    return books[body["color"]], before, board


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/config")
def config():
    return jsonify(CONFIG)


@app.post("/api/position")
def position():
    """Everything about a position that the book and the rules can answer."""
    book, before, board = read_request()

    def describe(move, on):
        return {"uci": move.uci(), "san": on.san(move)}

    sans, replay = [], chess.Board()
    for move in board.move_stack:
        sans.append(replay.san_and_push(move))

    correct, options = None, []
    if board.turn == book.color:
        if entry := book.mine.get(board.epd()):
            correct = describe(entry[0], board)
    else:
        options = opponent_options(board, book.theirs.get(board.epd(), ()))

    verdict = None  # how your last move compares to the book
    if before and before.turn == book.color:
        if entry := book.mine.get(before.epd()):
            move = board.peek()
            result = ("correct" if move == entry[0]
                      else "also_good" if move in entry[1] else "wrong")
            verdict = {"result": result, "book": describe(entry[0], before)}

    outcome = board.outcome(claim_draw=True)
    return jsonify({
        "fen": board.fen(),
        "turn": "white" if board.turn == chess.WHITE else "black",
        "legal": [move.uci() for move in board.legal_moves],
        "sans": sans,
        "correct": correct,
        "options": options,
        "verdict": verdict,
        "over": outcome.termination.name.replace("_", " ").lower() if outcome else None,
    })


@app.post("/api/score")
def score():
    """White's score for a position, fetched and cached if it's new.

    If your last move wasn't the book move, also return the book move's score
    and how much worse yours is, in pawns (negative if yours scores better).
    """
    book, before, board = read_request()
    if board.is_game_over():
        return jsonify({"score": board.result(), "depth": None})
    try:
        found = evaluate(board)
        if not found:
            return jsonify({"score": None, "depth": None})
        pv, depth = found
        reply = {"score": score_text(pv), "depth": depth}
        if before and before.turn == book.color:
            entry = book.mine.get(before.epd())
            if entry and entry[0] != board.peek():
                before.push(entry[0])
                if best := evaluate(before):
                    sign = 1 if book.color == chess.WHITE else -1
                    gap = sign * (centipawns(best[0]) - centipawns(pv))
                    reply["book_score"] = score_text(best[0])
                    # A gap involving a forced mate isn't a number of pawns.
                    mate = "mate" in best[0] or "mate" in pv
                    reply["loss"] = None if mate else gap / 100
        return jsonify(reply)
    except (requests.RequestException, RuntimeError) as error:
        print(f"Score lookup failed: {error}")
        limited = isinstance(error, RuntimeError)
        message = "Rate limited by Lichess" if limited else "Couldn't reach Lichess"
        return jsonify({"error": message}), 503


if __name__ == "__main__":
    print(f"Open http://localhost:{CONFIG['port']}")
    app.run(port=CONFIG["port"])

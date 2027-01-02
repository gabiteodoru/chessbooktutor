# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "flask", "numpy", "requests", "python-dotenv"]
# ///
"""Practise openings on a board in your browser.

Run with: uv run drill.py, then open the address it prints.
Settings are in drill_config.toml. See the README for how it works.
"""

import json
import logging
import tomllib

import chess
from flask import Flask, jsonify, request

from history import PLAYED, History, statistics
from judging import Judge
from move_tools import piece_lead, read_moves
from opponent import Explorer, Opponent
from position_index import HERE, Popularity, Scores
from saved_scores import LiveCache
from scores import score_text
from stockfish import Stockfish

MAX_N = 13
REMEMBERED = ("color", "choose", "n")  # settings changed in the app


def create_app(config, judge, opponent, history, typical, settings_file):
    app = Flask(__name__)
    settings = {name: config[name] for name in REMEMBERED}
    if settings_file.exists():
        settings |= json.loads(settings_file.read_text())

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/settings")
    def get_settings():
        return jsonify({**settings, "reply_delay_ms": config["reply_delay_ms"], "max_n": MAX_N})

    @app.post("/api/settings")
    def save_settings():
        settings.update({k: v for k, v in request.get_json().items() if k in REMEMBERED})
        settings_file.write_text(json.dumps(settings, indent=2) + "\n")
        return jsonify(settings)

    @app.post("/api/log")
    def log():
        """Add something you or the opponent did to the training history."""
        body = request.get_json()
        kind, moves = body["type"], body["moves"]
        if kind not in PLAYED:
            return jsonify({"error": f"Unknown event: {kind}"}), 400
        details = {"line": body["line"], "color": body["color"], "moves": " ".join(moves)}
        board = read_moves(moves)
        if kind == "move":
            details |= {"move": board.pop().uci(), "by": body["by"]}
            details["position"] = board.epd()
        elif kind == "help":
            details["position"] = board.epd()
        elif kind == "n":
            details["n"] = body["n"]
        history.add(kind, **details)
        return jsonify({})

    @app.post("/api/score")
    def score():
        """Get a score from Stockfish if there's none. Ask again until it's done."""
        board = read_moves(request.get_json()["moves"])
        found, depth, done, error = judge.line_score(board)
        return jsonify({"score": score_text(found), "depth": depth, "done": done, "error": error})

    @app.post("/api/position")
    def position():
        board = read_moves(request.get_json()["moves"])
        judge.look_at(board)
        sans, captured, replay = [], [], chess.Board()
        for move in board.move_stack:
            if replay.is_capture(move):
                # The square is empty when it's en passant.
                taken = replay.piece_at(move.to_square) or chess.Piece(chess.PAWN, not replay.turn)
                captured.append(("w" if taken.color else "b") + taken.symbol().upper())
            sans.append(replay.san_and_push(move))
        outcome = board.outcome()
        if outcome:
            score, depth = outcome.result(), None
        else:
            score, depth = judge.saved.line_score(board)
            score = score_text(score)
        legal = [move.uci() for move in board.legal_moves]
        return jsonify({
            "fen": board.fen(),
            "legal": legal,
            "check": chess.square_name(board.king(board.turn)) if board.is_check() else None,
            # Moves that are illegal only because they leave the king in check.
            "exposing": [move.uci() for move in board.pseudo_legal_moves if move.uci() not in legal],
            "sans": sans,
            "captured": captured,  # e.g. ["bP", "wN"]
            # From the board, not the captures, so that promotions count.
            "lead": piece_lead(board),
            "score": score,
            "depth": depth,
            # Whether our own Stockfish has listed the best moves here.
            "asked": judge.saved.listed_by_stockfish(board),
            "over": outcome.termination.name.replace("_", " ").lower() if outcome else None,
        })

    @app.post("/api/checks")
    def checks():
        """What's known about each of your moves. The opponent's are null."""
        body = request.get_json()
        mine = chess.WHITE if body["color"] == "white" else chess.BLACK
        board, found = chess.Board(), []
        for uci in body["moves"]:
            move = board.parse_uci(uci)
            found.append(judge.verdict(board, move) if board.turn == mine else None)
            board.push(move)
        return jsonify(found)

    @app.post("/api/reply")
    def reply():
        """Choose the opponent's move."""
        board = read_moves(request.get_json()["moves"])
        try:
            move, by = opponent.pick(board)
        except RuntimeError as error:
            return jsonify({"error": str(error)}), 503
        return jsonify({"uci": move.uci(), "by": by})

    def describe(board, move, played, total):
        """How bad and how popular a move is, with None for what isn't known."""
        delta = judge.saved.shown_delta(board, move)
        return {"uci": move.uci(), "san": board.san(move),
                "delta": None if delta is None else delta / 100,
                "share": played / total if total else None}

    @app.post("/api/last")
    def last():
        """How popular the last move is. Separate from the position, since the opening
        explorer can take a while."""
        board = read_moves(request.get_json()["moves"])
        move = board.pop()
        popular = opponent.popular(board)
        total = sum(popular.values())
        return jsonify({"share": popular.get(move, 0) / total if total else None})

    @app.post("/api/last_delta")
    def last_delta():
        """How bad the opponent's last move is. Ask again until it's done. With `ask`,
        only our own Stockfish's answer will do."""
        body = request.get_json()
        board = read_moves(body["moves"])
        move, error = board.pop(), None
        if body.get("ask"):
            delta, done, error = judge.ask_their_delta(board, move)
        else:
            delta, done = judge.their_delta(board, move)
        return jsonify({"delta": None if delta is None else delta / 100, "done": done,
                        "asked": judge.saved.from_stockfish(board, move), "error": error})

    @app.post("/api/options")
    def options():
        """The moves the opponent could play, their best first."""
        board = read_moves(request.get_json()["moves"])
        found = []
        for move, played, total in opponent.options(board):
            option = describe(board, move, played, total)
            delta = option["delta"]
            found.append(((delta is None, delta or 0, -played), option))
        found.sort(key=lambda item: item[0])
        return jsonify([option for _, option in found])

    @app.post("/api/top")
    def top():
        """The best moves here, good or not. Ask again until it's done. With `ask`, only
        our own Stockfish's answer will do."""
        body = request.get_json()
        board = read_moves(body["moves"])
        moves, done, depth, error = judge.list_top(board, body.get("ask", False))
        return jsonify({
            "asked": judge.saved.listed_by_stockfish(board),
            "moves": [{"uci": move.uci(), "san": board.san(move), "delta": delta / 100}
                      for move, delta in moves.items()],
            "score": score_text(judge.listing_score(board)), "done": done, "depth": depth, "error": error})

    @app.get("/api/stats")
    def stats():
        color = request.args.get("color") or None
        return jsonify(statistics(
            history, config["judging"]["good"], config["stats"], typical, color))

    return app


def main():
    config = tomllib.loads((HERE / "drill_config.toml").read_text())
    history = History(HERE / "history.jsonl")
    live = LiveCache(HERE / "data/live_cache.jsonl")
    stockfish = Stockfish(config["stockfish"])
    judge = Judge(config, Scores(), live, history, stockfish)
    opponent = Opponent(config, judge, Popularity(), Explorer(config, live))
    typical = json.loads((HERE / "typical_player.json").read_text())
    app = create_app(config, judge, opponent, history, typical, HERE / "settings.json")
    # Finish checks that were still running when the app was last closed.
    for position, uci in history.unjudged():
        judge.verdict(chess.Board(f"{position} 0 1"), chess.Move.from_uci(uci))
    # Don't print every request. Errors are still shown.
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"Open http://localhost:{config['port']}")
    try:
        app.run(port=config["port"])
    finally:
        stockfish.close()


if __name__ == "__main__":
    main()

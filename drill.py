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
from judging import Judge, LiveCache, score_text
from opponent import Explorer, Opponent
from position_index import HERE, Popularity, Scores
from stockfish import Stockfish

MAX_N = 13
REMEMBERED = ("color", "choose", "n")  # settings changed in the app
PIECE_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}


def read_moves(moves):
    board = chess.Board()
    for uci in moves:
        board.push(board.parse_uci(uci))
    return board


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

    def saved_score(board):
        """(score, depth) of a position, or (None, None)."""
        score, depth = judge.position_score(board)
        if score is None and board.move_stack:
            move = board.pop()
            score, depth = judge.move_score(board, move)
            board.push(move)
        return score, depth

    @app.post("/api/score")
    def score():
        """Get a score from Stockfish if there's none. Ask again until it's done."""
        board = read_moves(request.get_json()["moves"])
        found, depth = saved_score(board)
        done, error = found is not None, None
        if not done:
            # Your last move is checked first. If it's the last move on the board, that
            # check finds this score too.
            before = board.copy()
            checking = any(judge.is_checking(before, before.pop())
                           for _ in range(min(2, len(board.move_stack))))
            if not checking:
                found, depth, done, error = judge.find_score(board)
        return jsonify({"score": score_text(found), "depth": depth, "done": done, "error": error})

    @app.post("/api/position")
    def position():
        board = read_moves(request.get_json()["moves"])
        sans, captured, replay = [], [], chess.Board()
        for move in board.move_stack:
            if replay.is_capture(move):
                # The square is empty when it's en passant.
                taken = replay.piece_at(move.to_square) or chess.Piece(chess.PAWN, not replay.turn)
                captured.append(("w" if taken.color else "b") + taken.symbol().upper())
            sans.append(replay.san_and_push(move))
        # From the board, not the captures, so that promotions count.
        lead = sum(value * (len(board.pieces(kind, chess.WHITE)) - len(board.pieces(kind, chess.BLACK)))
                   for kind, value in PIECE_VALUES.items())
        outcome = board.outcome()
        if outcome:
            score, depth = outcome.result(), None
        else:
            score, depth = saved_score(board)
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
            "lead": lead,  # White's lead in piece values
            "score": score,
            "depth": depth,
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
        loss = judge.shown_loss(board, move)
        return {"uci": move.uci(), "san": board.san(move),
                "loss": None if loss is None else loss / 100,
                "share": played / total if total else None}

    @app.post("/api/last")
    def last():
        """Describe the last move. Separate from the position, since the opening
        explorer can take a while."""
        board = read_moves(request.get_json()["moves"])
        move = board.pop()
        popular = opponent.popular(board)
        return jsonify(describe(board, move, popular.get(move, 0), sum(popular.values())))

    @app.post("/api/options")
    def options():
        """The moves the opponent could play, their best first."""
        board = read_moves(request.get_json()["moves"])
        found = []
        for move, played, total in opponent.options(board):
            option = describe(board, move, played, total)
            loss = option["loss"]
            found.append(((loss is None, loss or 0, -played), option))
        found.sort(key=lambda item: item[0])
        return jsonify([option for _, option in found])

    @app.post("/api/top")
    def top():
        """The best moves here, good or not. Ask again until it's done."""
        board = read_moves(request.get_json()["moves"])
        moves, done, depth, error = judge.list_top(board)
        return jsonify({
            "moves": [{"uci": move.uci(), "san": board.san(move), "loss": loss / 100}
                      for move, loss in moves.items()],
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

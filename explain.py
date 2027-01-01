# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "flask", "numpy"]
# ///
"""See why a move is good or bad, by asking "what if?" on a board in your browser.

Run with: uv run explain.py ["e4 e5 Nf3 f6"], then open the address it prints.

An experiment, separate from the drill app. It starts with the last move you give it.
Stockfish answers with a single line, and you can step through that, and ask about any
other move along the way. Each question gets a line of its own, so they form a tree.

It reads the [stockfish] settings in drill_config.toml, but saves nothing. Close the
drill app first, or the two will slow each other down.
"""

import argparse
import logging
import re
import threading
import tomllib

import chess
import chess.engine
from flask import Flask, jsonify, request

from move_words import VALUES, describe_move
from position_index import HERE, MATE, MAX_CP, Popularity
from saved_scores import rounded_delta, score_text
from stockfish import white_score

PORT = 5001
SHOWN = 8  # half-moves of a line to show, since its end is the least reliable part
SUGGESTED = 5  # most moves to suggest asking about
POPULAR = 0.05  # suggest moves played at least this often...
MIN_GAMES = 20  # ...if there are this many games


# ---- Stockfish ----

class Answer:
    """What Stockfish says about a position so far."""

    def __init__(self, board):
        self.board = board.copy(stack=False)
        self.found = None  # (score, depth, line), replaced as a whole
        self.done = False
        self.error = None


class Answers:
    """Searches each position once. Two searches run at a time, newest first, and
    they're never interrupted."""

    def __init__(self, config):
        self.config = config
        self.limit = chess.engine.Limit(depth=config["depth"], time=config["seconds"])
        self.known = {}  # position -> Answer
        self.waiting = []
        self.engines = []
        self.changed = threading.Condition()
        for _ in range(2):
            threading.Thread(target=self._work, daemon=True).start()

    def get(self, board):
        with self.changed:
            answer = self.known.get(board.epd())
            if not answer or answer.error:  # asking again after an error tries again
                answer = self.known[board.epd()] = Answer(board)
                if outcome := board.outcome():
                    score = {True: MATE, False: -MATE, None: 0}[outcome.winner]
                    answer.found, answer.done = (score, None, []), True
                else:
                    self.waiting.append(answer)
                    self.changed.notify()
            return answer

    def _work(self):
        engine, game = None, object()  # one game, so that Stockfish keeps its memory
        while True:
            with self.changed:
                while not self.waiting:
                    self.changed.wait()
                answer = self.waiting.pop()
            try:
                if not engine:
                    engine = chess.engine.SimpleEngine.popen_uci(self.config["command"])
                    self.engines.append(engine)
                    engine.configure({"Threads": self.config["threads"],
                                      "Hash": self.config["hash_mb"]})
                with engine.analysis(answer.board, self.limit, game=game) as analysis:
                    for info in analysis:
                        if (info.get("pv") and "score" in info and "depth" in info
                                and not info.get("lowerbound") and not info.get("upperbound")):
                            answer.found = white_score(info["score"]), info["depth"], info["pv"]
                if not answer.found:
                    raise RuntimeError("Stockfish found nothing")
            except Exception as error:
                print(f"Stockfish failed: {error!r}")
                answer.error = str(error) or type(error).__name__
                if engine:
                    self.engines.remove(engine)
                    engine.close()
                    engine = None
            answer.done = True

    def close(self):
        for engine in list(self.engines):
            engine.close()


# ---- Moves and scores ----

def read_moves(moves):
    """A board after these moves, where "0000" means the player passes."""
    board = chess.Board()
    for uci in moves:
        move = board.parse_uci(uci)
        if not move and board.is_check():
            raise ValueError("You can't pass while in check")
        board.push(move)
    return board


def read_text(text):
    """Read moves like "1. e4 e5 2. Nf3" into computer notation."""
    board = chess.Board()
    for san in re.sub(r"\d+\.+", " ", text).split():
        board.push_san(san)
    return [move.uci() for move in board.move_stack]


def name_move(board, move):
    dots = "." if board.turn == chess.WHITE else "..."
    return f"{board.fullmove_number}{dots} {board.san(move) if move else '(pass)'}"


def lead(board):
    """White's lead in piece values."""
    return sum(VALUES[piece.piece_type] * (1 if piece.color else -1)
               for piece in board.piece_map().values())


def score_words(score):
    if abs(score) == MATE:
        return f"{'White' if score > 0 else 'Black'} has won"
    if abs(score) > MAX_CP:
        return f"{'White' if score > 0 else 'Black'} mates in {MATE - abs(score)}"
    shown = score_text(score)
    return "even" if shown in ("+0.0", "-0.0") else \
        f"{'White' if score > 0 else 'Black'} is {shown[1:]} better"


def describe_step(board, move):
    """One move of a line, as the page needs it."""
    after = board.copy(stack=False)
    after.push(move)
    facts, targets = describe_move(board, move)
    return {"uci": move.uci(), "name": name_move(board, move), "facts": facts,
            "from": chess.square_name(move.from_square) if move else None,
            "to": chess.square_name(move.to_square) if move else None,
            "targets": [chess.square_name(square) for square in targets], "lead": lead(after)}


def suggest(board, popularity, bands):
    """Moves a person might wonder about, as [(move, why)]: popular ones first, then
    captures and checks."""
    found = {}
    played = popularity.moves(board, bands)
    total = sum(played.values())
    if total >= MIN_GAMES:
        for move, count in sorted(played.items(), key=lambda item: -item[1]):
            if count / total >= POPULAR:
                found[move] = f"{count / total:.0%} play this"
    last = board.move_stack[-1] if board.move_stack else None

    def gain(move):
        """Most tempting first: taking back, then the most valuable piece."""
        taken = board.piece_type_at(move.to_square) or chess.PAWN
        return bool(last) and move.to_square == last.to_square, VALUES[taken]

    for move in sorted(board.generate_legal_captures(), key=gain, reverse=True):
        found.setdefault(move, "takes something")
    for move in board.legal_moves:
        if board.is_check():
            found.setdefault(move, "gets out of check")
        elif board.gives_check(move):
            found.setdefault(move, "check")
    return list(found.items())[:SUGGESTED + 1]  # the page leaves out the line's own move


# ---- The page ----

def create_app(answers, popularity, bands, good, first):
    app = Flask(__name__)

    @app.errorhandler(ValueError)  # includes chess's errors about illegal moves
    def bad_moves(error):
        return jsonify({"error": str(error)}), 400

    @app.get("/")
    def index():
        return app.send_static_file("explain.html")

    @app.get("/api/first")
    def get_first():
        return jsonify(first)

    @app.post("/api/read")
    def read():
        moves = read_text(request.get_json()["text"])
        if not moves:
            raise ValueError("Type at least one move")
        return jsonify(moves)

    @app.post("/api/position")
    def position():
        board = read_moves(request.get_json()["moves"])
        return jsonify({
            "fen": board.fen(), "legal": [move.uci() for move in board.legal_moves],
            "turn": "White" if board.turn else "Black", "lead": lead(board),
            "check": chess.square_name(board.king(board.turn)) if board.is_check() else None,
            "over": board.is_game_over(),
            "suggested": [{"uci": move.uci(), "name": name_move(board, move), "why": why}
                          for move, why in suggest(board, popularity, bands)]})

    @app.post("/api/ask")
    def ask():
        """What happens after the last of these moves. Ask again until it's done."""
        after = read_moves(request.get_json()["moves"])
        before = after.copy()
        move = before.pop()
        answer = answers.get(after)
        # To say how far behind the best move it is, which makes no sense for a pass.
        other = answers.get(before) if move else None
        reply = {"done": answer.done and (not other or other.done),
                 "error": answer.error or (other and other.error), "score": None, "depth": None,
                 "best": None, "delta": None, "good": None, "value": None,
                 "start_lead": lead(before), "steps": [describe_step(before, move)]}
        if not answer.found:
            return jsonify(reply)
        score, depth, line = answer.found
        reply |= {"score": score_words(score), "depth": depth,
                  "value": score / 100 if abs(score) <= MAX_CP else None}
        board = after.copy(stack=False)
        for step in line[:SHOWN]:
            reply["steps"].append(describe_step(board, step))
            board.push(step)
        # Only once both are done, since scores from different depths don't compare well.
        if other and reply["done"] and not reply["error"]:
            best_score, _, best_line = other.found
            best = best_line[0]
            delta = 0 if best == move else rounded_delta(before, best_score, score)
            reply |= {"best": {"uci": best.uci(), "name": name_move(before, best)},
                      "delta": delta / 100, "good": delta <= good}
        return jsonify(reply)

    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("moves", nargs="?", default="e4 e5 Nf3 f6",
                        help='moves from the start. The last one is explained')
    args = parser.parse_args()
    try:
        first = read_text(args.moves)
    except ValueError as error:
        parser.error(f"Couldn't read the moves: {error}")
    if not first:
        parser.error("Give at least one move")
    config = tomllib.loads((HERE / "drill_config.toml").read_text())
    answers = Answers(config["stockfish"])
    app = create_app(answers, Popularity(), config["opponent"]["bands"],
                     round(config["judging"]["good"] * 100), first)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"Open http://localhost:{PORT}")
    try:
        app.run(port=PORT, threaded=True)
    finally:
        answers.close()


if __name__ == "__main__":
    main()

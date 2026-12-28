"""Decide how good moves are, for drill.py. Not a script.

Saved scores come first: Stockfish results from earlier sessions, and the scores
index. Stockfish runs only when those don't settle it. Scores are centipawns from
White's point of view, and losses are centipawns for the player who moved.
"""

import json
import threading
from collections import namedtuple

import chess

from position_index import MAX_CP, MATE
from stockfish import Check, Listing

# `ranked` means the moves are the best ones in order, with none skipped, so a
# move that isn't listed is worse than all of them.
Analysis = namedtuple("Analysis", "depth scores ranked source")

LISTED = 8  # moves Stockfish lists for "Show good moves"
CAP = 1000  # beyond 10 pawns, being further ahead makes no difference


def score_text(score):
    if score is None:
        return None
    if abs(score) > MAX_CP:
        return f"#{MATE - score}" if score > 0 else f"#-{MATE + score}"
    return f"{score / 100:+.2f}"


def get_loss(board, best, score):
    """How much worse `score` is than `best` for the side to move."""
    best, score = (max(-CAP, min(CAP, s)) for s in (best, score))
    return max(0, best - score if board.turn == chess.WHITE else score - best)


def best_score(board, scores):
    return (max if board.turn == chess.WHITE else min)(scores.values())


class LiveCache:
    """What was looked up or computed while playing. Can be rebuilt.

    Everything found is added to the file. The deepest is used, so a shallower
    result never replaces a deeper one.
    """

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.found = {}  # position -> list of Analysis
        self.games = {}  # position -> {move in computer notation: times played}
        if path.exists():
            for line in path.read_text().splitlines():
                self._add(json.loads(line))

    def _add(self, entry):
        if entry["kind"] == "games":
            self.games[entry["position"], entry["filters"]] = entry["moves"]
        else:
            scores = {chess.Move.from_uci(uci): s for uci, s in entry["scores"].items()}
            self.found.setdefault(entry["position"], []).append(
                Analysis(entry["depth"], scores, entry["ranked"], "Stockfish"))

    def _save(self, entry):
        with self.lock:
            self._add(entry)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(entry) + "\n")

    def analyses(self, board):
        return list(self.found.get(board.epd(), ()))

    def add_analysis(self, board, depth, scores, ranked):
        self._save({"kind": "scores", "source": "Stockfish", "position": board.epd(),
                    "depth": depth, "ranked": ranked,
                    "scores": {move.uci(): score for move, score in scores.items()}})

    def add_games(self, position, filters, moves):
        self._save({"kind": "games", "source": "explorer", "position": position,
                    "filters": filters, "moves": moves})


class Judge:
    def __init__(self, config, scores, live, history, stockfish):
        rules = config["judging"]
        self.good = round(rules["good"] * 100)
        self.close = round(rules["close"] * 100)
        self.min_depth = rules["min_depth"]
        self.margins = [(depth, margin * 100)
                        for depth, margin in config["stockfish"]["early_margins"]]
        self.scores, self.live = scores, live
        self.history, self.stockfish = history, stockfish
        self.lock = threading.Lock()
        self.checks = {}  # (position, move) -> Check
        self.listings = {}  # position -> Listing

    # ---- Saved scores ----

    def analyses(self, board, min_depth=0):
        """Everything saved about a position, deepest first."""
        found = self.live.analyses(board) + [
            Analysis(depth, moves, True, "Lichess")
            for depth, moves in self.scores.analyses(board)]
        return sorted((a for a in found if a.depth >= min_depth and a.scores),
                      key=lambda a: -a.depth)

    def reach(self, board, analysis):
        """How far behind the best the last listed move is."""
        top = best_score(board, analysis.scores)
        return max(get_loss(board, top, score) for score in analysis.scores.values())

    def saved_loss(self, board, move):
        """Return (loss, at_least, depth, source), or None if nothing saved settles it.

        With at_least, the move is worse than every listed one, by an unknown amount.
        """
        found = self.analyses(board, self.min_depth)
        for a in found:
            if move in a.scores:
                loss = get_loss(board, best_score(board, a.scores), a.scores[move])
                return loss, False, a.depth, a.source
            if a.ranked and (reach := self.reach(board, a)) > self.good:
                return reach, True, a.depth, a.source
        # The position after the move may have its own score. That's a different
        # analysis, so only trust it when the answer is clear.
        child = board.copy(stack=False)
        child.push(move)
        after = self.analyses(child, self.min_depth)
        if found and after:
            loss = get_loss(board, best_score(board, found[0].scores),
                            best_score(child, after[0].scores))
            if loss <= self.good - self.close or loss > self.good + 2 * self.close:
                return loss, False, min(found[0].depth, after[0].depth), after[0].source
        return None

    def position_score(self, board):
        """(score, depth) from the deepest saved analysis, or (None, None)."""
        found = self.analyses(board)
        return (best_score(board, found[0].scores), found[0].depth) if found else (None, None)

    def move_score(self, board, move):
        """(score, depth) after a move, or (None, None)."""
        child = board.copy(stack=False)
        child.push(move)
        score, depth = self.position_score(child)
        if score is None:
            for a in self.analyses(board):
                if move in a.scores:
                    return a.scores[move], a.depth
        return score, depth

    def good_moves(self, board):
        """{move: score} for every move known to be good, best first."""
        found = {}
        for a in self.analyses(board, self.min_depth):
            for move, score in a.scores.items():
                if move not in found:
                    loss, at_least, *_ = self.saved_loss(board, move)
                    if loss <= self.good and not at_least:
                        found[move] = score
        # Good moves you've played yourself.
        for uci, verdict in self.history.verdicts_at(board.epd()).items():
            move = chess.Move.from_uci(uci)
            if verdict["loss"] <= self.good and not verdict["at_least"] and move not in found:
                found[move] = self.move_score(board, move)[0]
        sign = -1 if board.turn == chess.WHITE else 1
        return dict(sorted(found.items(), key=lambda item: (
            item[1] is None, sign * (item[1] or 0))))

    def is_complete(self, board):
        """Whether the saved lists cover every good move."""
        legal = board.legal_moves.count()
        return any(a.ranked and (len(a.scores) >= legal or self.reach(board, a) > self.good)
                   for a in self.analyses(board, self.min_depth))

    # ---- Verdicts ----

    def level(self, loss):
        return "good" if loss <= self.good else "bad"

    def is_bad_early(self, depth, loss):
        margins = [margin for start, margin in self.margins if depth >= start]
        return bool(margins) and loss > self.good + margins[-1]

    def verdict(self, board, move):
        """What's known about a move so far, starting a check if it's needed.

        `state` is "done", "checking" or "error". While checking, `level` is set
        only once the move is clearly bad.
        """
        key = board.epd(), move.uci()
        with self.lock:
            if saved := self.history.verdicts_at(key[0]).get(key[1]):
                return self.describe(board, saved)
            check = self.checks.get(key)
            if not check:
                if board.legal_moves.count() == 1:
                    return self.describe(board, self.record(key, 0, False, None, "only move"))
                found = self.saved_loss(board, move)
                if found:
                    loss, at_least, depth, source = found
                    if not at_least:
                        return self.describe(board, self.record(key, loss, False, depth, source))
                check = Check(board, move, get_loss, self.is_bad_early)
                # Already known to be bad, so Stockfish only finds out how bad.
                check.known = found
                self.checks[key] = check
                self.stockfish.submit(check, self.finish)
            return self.describe_check(check)

    def record(self, key, loss, at_least, depth, source):
        verdict = {"position": key[0], "move": key[1], "loss": loss, "at_least": at_least,
                   "depth": depth, "source": source}
        self.history.add_verdict(verdict)
        return verdict

    def finish(self, check):
        key = check.board.epd(), check.move.uci()
        progress = check.progress
        with self.lock:
            if check.error:
                if check.known:
                    self.record(key, *check.known)
                return
            self.live.add_analysis(
                check.board, progress["depth"],
                {progress["best"]: progress["best_score"], check.move: progress["score"]},
                ranked=False)
            loss, at_least, source = progress["loss"], False, "Stockfish"
            if check.known and check.known[0] >= loss:
                loss, at_least, _, source = check.known
            self.record(key, loss, at_least, progress["depth"], source)
            del self.checks[key]

    def describe(self, board, verdict):
        return {"state": "done", "level": self.level(verdict["loss"]),
                "loss": verdict["loss"] / 100, "at_least": verdict["at_least"],
                "depth": verdict["depth"], "source": verdict["source"], "score": None}

    def describe_check(self, check):
        progress = check.progress
        reply = {"state": "error" if check.error else "checking", "level": None,
                 "loss": None, "at_least": False, "depth": None, "source": "Stockfish",
                 "score": None}
        if progress:
            reply |= {"depth": progress["depth"], "loss": progress["loss"] / 100,
                      "score": score_text(progress["score"])}
            if progress["bad"]:
                reply["level"] = self.level(progress["loss"])
        if check.known and (not progress or progress["loss"] < check.known[0]):
            reply |= {"loss": check.known[0] / 100, "at_least": True}
        if check.known:
            reply["level"] = self.level(max(check.known[0], progress["loss"] if progress else 0))
        return reply

    # ---- Show good moves ----

    def list_good(self, board):
        """Return (moves with scores, done, depth reached, error)."""
        key = board.epd()
        with self.lock:
            if self.is_complete(board) or board.is_game_over():
                return self.good_moves(board), True, None, None
            listing = self.listings.get(key)
            if not listing or listing.error:
                if listing:
                    del self.listings[key]  # so that asking again tries again
                    return self.good_moves(board), True, None, listing.error
                listing = self.listings[key] = Listing(board, LISTED)
                self.stockfish.submit(listing, self.finish_listing)
            progress = listing.progress
            if not progress:
                return self.good_moves(board), listing.done, None, None
            top = best_score(board, progress["scores"])
            good = {move: score for move, score in progress["scores"].items()
                    if get_loss(board, top, score) <= self.good}
            # Once done, add any that were saved before.
            if listing.done:
                good = {**self.good_moves(board), **good}
            return good, listing.done, progress["depth"], None

    def finish_listing(self, listing):
        if not listing.error:
            self.live.add_analysis(listing.board, listing.progress["depth"],
                                   listing.progress["scores"], ranked=True)

"""Decide how good moves are, for drill.py. Not a script.

Saved scores come first: Stockfish results from earlier sessions, and the scores
index. Stockfish runs only when those don't settle it. Scores are centipawns from
White's point of view, and losses are centipawns for the player who moved.

Scores are rounded to a tenth of a pawn as they come in, from saved lists or from
Stockfish, because finer differences are mostly noise. Files keep them unrounded.
Losses from different analyses can be compared, but scores can't: one analysis
often scores the whole position higher.
"""

import json
import threading
from collections import namedtuple

import chess

from position_index import MAX_CP, MATE
from stockfish import Check, Listing

# `ranked` means the moves are the best ones in order, with none skipped, so a
# move that isn't listed is worse than all of them. `decides` marks a deeper search
# made because sources disagreed, which counts before any other.
Analysis = namedtuple("Analysis", "depth scores ranked source decides", defaults=[False])

LISTED = 8  # moves Stockfish lists for "Show good moves"
CAP = 1000  # beyond 10 pawns, being further ahead makes no difference


def round_score(score):
    """Round centipawns to a tenth of a pawn, halves away from zero. Mates stay exact."""
    if abs(score) > MAX_CP:
        return score
    size = (abs(score) + 5) // 10 * 10
    return size if score > 0 else -size


def score_text(score):
    if score is None:
        return None
    if abs(score) > MAX_CP:
        return f"#{MATE - score}" if score > 0 else f"#-{MATE + score}"
    return f"{round_score(score) / 100:+.1f}"


def get_loss(board, best, score):
    """How much worse `score` is than `best` for the side to move."""
    best, score = (max(-CAP, min(CAP, s)) for s in (best, score))
    return max(0, best - score if board.turn == chess.WHITE else score - best)


def rounded_loss(board, best, score):
    return get_loss(board, round_score(best), round_score(score))


def best_score(board, scores):
    return (max if board.turn == chess.WHITE else min)(scores.values())


def get_losses(board, scores):
    """{move: loss} within one analysis."""
    top = best_score(board, scores)
    return {move: rounded_loss(board, top, score) for move, score in scores.items()}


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
                Analysis(entry["depth"], scores, entry["ranked"], "Stockfish",
                         entry.get("decides", False)))

    def _save(self, entry):
        with self.lock:
            self._add(entry)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(entry) + "\n")

    def analyses(self, board):
        return list(self.found.get(board.epd(), ()))

    def add_analysis(self, board, depth, scores, ranked, decides=False):
        self._save({"kind": "scores", "source": "Stockfish", "position": board.epd(),
                    "depth": depth, "ranked": ranked, "decides": decides,
                    "scores": {move.uci(): score for move, score in scores.items()}})

    def add_games(self, position, filters, moves):
        self._save({"kind": "games", "source": "explorer", "position": position,
                    "filters": filters, "moves": moves})


class Judge:
    def __init__(self, config, scores, live, history, stockfish):
        rules = config["judging"]
        self.good = round(rules["good"] * 100)
        self.close = round(rules["close"] * 100)
        self.disagree = round(rules["disagree"] * 100)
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
        """Everything saved about a position, with rounded scores.

        Searches that settled a disagreement come first, then the deepest.
        """
        found = self.live.analyses(board) + [
            Analysis(depth, moves, True, "Lichess")
            for depth, moves in self.scores.analyses(board)]
        found = sorted((a for a in found if a.depth >= min_depth and a.scores),
                       key=lambda a: (not a.decides, -a.depth))
        return [a._replace(scores={move: round_score(s) for move, s in a.scores.items()})
                for a in found]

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
        """(score, depth) from the first saved analysis, or (None, None)."""
        found = self.analyses(board)
        return (best_score(board, found[0].scores), found[0].depth) if found else (None, None)

    def listing_score(self, board):
        """The position's score, from a running "Show good moves" if nothing's saved."""
        score, _ = self.position_score(board)
        listing = self.listings.get(board.epd())
        if score is None and listing and listing.progress:
            score = best_score(board, listing.progress["scores"])
        return score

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
        """{move: loss} for every move known to be good, best first."""
        found = {}
        for a in self.analyses(board, self.min_depth):
            for move in a.scores:
                if move not in found:
                    loss, at_least, *_ = self.saved_loss(board, move)
                    if loss <= self.good and not at_least:
                        found[move] = loss
        # Good moves you've played yourself, unless saved scores now say otherwise.
        for uci, verdict in self.history.verdicts_at(board.epd()).items():
            move, loss = chess.Move.from_uci(uci), round_score(verdict["loss"])
            if (loss <= self.good and not verdict["at_least"] and move not in found
                    and not self.saved_loss(board, move)):
                found[move] = loss
        return dict(sorted(found.items(), key=lambda item: item[1]))

    def is_complete(self, board):
        """Whether the saved lists cover every good move."""
        legal = board.legal_moves.count()
        return any(a.ranked and (len(a.scores) >= legal or self.reach(board, a) > self.good)
                   for a in self.analyses(board, self.min_depth))

    # ---- Verdicts ----

    def level(self, loss):
        return "good" if round_score(loss) <= self.good else "bad"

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
            check = self.checks.get(key)
            if not check and (saved := self.history.verdicts_at(key[0]).get(key[1])):
                # Later searches may have changed what the arrows show, so keep up.
                now = self.saved_loss(board, move)
                if now and not now[1] and now[0] != round_score(saved["loss"]):
                    saved = self.record(key, *now)
                return self.describe(board, saved)
            if not check:
                if board.legal_moves.count() == 1:
                    return self.describe(board, self.record(key, 0, False, None, "only move"))
                found = self.saved_loss(board, move)
                if found:
                    loss, at_least, depth, source = found
                    if not at_least:
                        return self.describe(board, self.record(key, loss, False, depth, source))
                check = self.start_check(board, move, found)
            return self.describe_check(check)

    def start_check(self, board, move, known, first=None):
        """Have Stockfish check a move, more deeply if `first` has an earlier result."""
        check = Check(board, move, rounded_loss, self.is_bad_early)
        # Already known to be bad, so Stockfish only finds out how bad.
        check.known = known
        check.first, check.deeper = first, first is not None
        self.checks[board.epd(), move.uci()] = check
        self.stockfish.submit(check, self.finish)
        return check

    def disagrees(self, board, scores):
        """Whether a new search puts a move much nearer or further from the best
        than what's already saved. Compares losses, since scores can all shift."""
        saved = self.analyses(board, self.min_depth)
        for move, loss in get_losses(board, scores).items():
            for a in saved:
                if move in a.scores:
                    if abs(loss - get_losses(board, a.scores)[move]) > self.disagree:
                        return True
                    break
        return False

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
                if result := check.first or check.known:
                    self.record(key, *result)
                    del self.checks[key]
                return
            scores = {progress["best"]: progress["best_score"], check.move: progress["score"]}
            disagrees = not check.deeper and self.disagrees(check.board, scores)
            self.live.add_analysis(
                check.board, progress["depth"], scores, ranked=False, decides=check.deeper)
            result = progress["loss"], False, progress["depth"], "Stockfish"
            if check.known and not check.deeper and check.known[0] >= progress["loss"]:
                loss, at_least, _, source = check.known
                result = loss, at_least, progress["depth"], source
            if disagrees:
                self.start_check(check.board, check.move, check.known, first=result)
                return
            self.record(key, *result)
            del self.checks[key]

    def describe(self, board, verdict):
        return {"state": "done", "level": self.level(verdict["loss"]),
                "loss": round_score(verdict["loss"]) / 100, "at_least": verdict["at_least"],
                "depth": verdict["depth"], "source": verdict["source"], "score": None}

    def describe_check(self, check):
        progress = check.progress
        reply = {"state": "error" if check.error else "checking", "level": None,
                 "loss": None, "at_least": False, "depth": None, "source": "Stockfish",
                 "score": None}
        if progress:
            reply |= {"depth": progress["depth"], "loss": round_score(progress["loss"]) / 100,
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
        """Return ({move: loss}, done, depth reached, error)."""
        key = board.epd()
        with self.lock:
            listing = self.listings.get(key)
            running = listing and not listing.done and not listing.error
            if not running and (self.is_complete(board) or board.is_game_over()):
                return self.good_moves(board), True, None, None
            if not listing or listing.error:
                if listing:
                    del self.listings[key]  # so that asking again tries again
                    return self.good_moves(board), True, None, listing.error
                listing = self.start_listing(board)
            done, progress = listing.done, listing.progress
            depth = progress["depth"] if progress else None
            # A deeper search starts again from depth 1, so its first results are worse
            # than what's already shown.
            if not progress or (listing.deeper and not done):
                return self.good_moves(board), done, depth, None
            good = {move: loss for move, loss in get_losses(board, progress["scores"]).items()
                    if loss <= self.good}
            # Once done, go by the same saved losses as verdicts do. This search only
            # decides about moves that nothing saved settles.
            if done:
                good = {move: loss for move, loss in good.items()
                        if not self.saved_loss(board, move)} | self.good_moves(board)
            return dict(sorted(good.items(), key=lambda item: item[1])), done, depth, None

    def start_listing(self, board, deeper=False):
        listing = self.listings[board.epd()] = Listing(board, LISTED)
        listing.deeper = deeper
        self.stockfish.submit(listing, self.finish_listing)
        return listing

    def finish_listing(self, listing):
        if listing.error:
            return
        with self.lock:
            depth, scores = listing.progress["depth"], listing.progress["scores"]
            disagrees = not listing.deeper and self.disagrees(listing.board, scores)
            self.live.add_analysis(
                listing.board, depth, scores, ranked=True, decides=listing.deeper)
            if disagrees:
                self.start_listing(listing.board, deeper=True)

"""Decide how good moves are, and what Stockfish should search. Not a script.

Saved scores come first (see saved_scores.py). Stockfish runs only when those don't
settle it. This is the only place that decides which searches to start, and
stockfish.py runs them.
"""

import threading
import time

from saved_scores import (LISTED, SavedScores, best_first, best_score, get_deltas, round_score,
                          rounded_delta, score_text)
from stockfish import Check, Listing

# How urgent each kind of search is, most urgent first. None interrupts another.
WAITED_FOR = 0  # the opponent's move, and "Show top moves"
CHECK = 1  # how good your move was
SCORE = 2  # a position without a score
DEEPER = 3  # settling a disagreement, which can take a while


class Judge:
    def __init__(self, config, scores, live, history, stockfish):
        rules = config["judging"]
        self.saved = SavedScores(rules, scores, live, history)
        self.good = self.saved.good
        self.disagree = round(rules["disagree"] * 100)
        self.margins = [(depth, margin * 100)
                        for depth, margin in config["stockfish"]["early_margins"]]
        self.live, self.history, self.stockfish = live, history, stockfish
        self.lock = threading.Lock()
        self.checks = {}  # (position, move) -> Check
        self.listings = {}  # position -> Listing
        self.scorings = {}  # position -> Listing of only the best move, to get a score
        self.here = None  # the position on the board, once the page has shown one

    def look_at(self, board):
        """Note which position is on the board now, and drop searches that were only
        for showing an earlier one. Checks stay, since the stats need them."""
        with self.lock:
            self.here = board.epd()
            for searches in (self.listings, self.scorings):
                for position, search in list(searches.items()):
                    if (position != self.here and not search.deeper
                            and self.stockfish.drop(search)):
                        del searches[position]

    # ---- Verdicts ----

    def level(self, delta):
        return "good" if round_score(delta) <= self.good else "bad"

    def is_bad_early(self, depth, delta):
        margins = [margin for start, margin in self.margins if depth >= start]
        return bool(margins) and delta > self.good + margins[-1]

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
                now = self.saved.settled_delta(board, move)
                if now and now[0] != round_score(saved["loss"]):
                    saved = self.record(key, *now)
                return self.describe(board, saved)
            if not check:
                if board.legal_moves.count() == 1:
                    return self.describe(board, self.record(key, 0, None, "only move"))
                if found := self.saved.settled_delta(board, move):
                    return self.describe(board, self.record(key, *found))
                check = self.start_check(board, move)
            return self.describe_check(check)

    def start_check(self, board, move, first=None):
        """Have Stockfish check a move, more deeply if `first` has an earlier result."""
        check = Check(board, move, rounded_delta, self.is_bad_early)
        check.first, check.deeper = first, first is not None
        self.checks[board.epd(), move.uci()] = check
        self.stockfish.submit(check, self.finish, DEEPER if check.deeper else CHECK)
        return check

    def disagrees(self, board, scores):
        """Whether a new search puts a move much nearer or further from the best
        than what's already saved. Compares deltas, since scores can all shift."""
        saved = self.saved.analyses(board, self.saved.min_depth)
        for move, delta in get_deltas(board, scores).items():
            for a in saved:
                if move in a.scores:
                    if abs(delta - get_deltas(board, a.scores)[move]) > self.disagree:
                        return True
                    break
        return False

    def record(self, key, delta, depth, source):
        verdict = {"position": key[0], "move": key[1], "loss": delta,
                   "depth": depth, "source": source}
        self.history.add_verdict(verdict)
        return verdict

    def finish(self, check):
        key = check.board.epd(), check.move.uci()
        progress = check.progress
        with self.lock:
            if check.error:
                if check.first:
                    self.record(key, *check.first)
                    del self.checks[key]
                return
            scores = {progress["best"]: progress["best_score"], check.move: progress["score"]}
            disagrees = not check.deeper and self.disagrees(check.board, scores)
            self.live.add_analysis(
                check.board, progress["depth"], scores, ranked=False, decides=check.deeper)
            result = progress["delta"], progress["depth"], "Stockfish"
            if disagrees:
                self.start_check(check.board, check.move, first=result)
                return
            self.record(key, *result)
            del self.checks[key]

    def describe(self, board, verdict):
        return {"state": "done", "level": self.level(verdict["loss"]),
                "delta": round_score(verdict["loss"]) / 100,
                "depth": verdict["depth"], "source": verdict["source"], "score": None}

    def describe_check(self, check):
        progress = check.progress
        reply = {"state": "error" if check.error else "checking", "level": None,
                 "delta": None, "depth": None, "source": "Stockfish", "score": None}
        if progress:
            reply |= {"depth": progress["depth"], "delta": round_score(progress["delta"]) / 100,
                      "score": score_text(progress["score"])}
            if progress["bad"]:
                reply["level"] = self.level(progress["delta"])
        return reply

    # ---- Positions without a score ----

    def is_checking(self, board, move):
        check = self.checks.get((board.epd(), move.uci()))
        return bool(check and not check.error)

    def line_score(self, board):
        """Like find_score(), for a board with the moves that led to it."""
        score, depth = self.saved.line_score(board)
        if score is not None:
            return score, depth, True, None
        # Your last move is checked first. If it's the last move on the board, that
        # check finds this score too.
        before = board.copy()
        if any(self.is_checking(before, before.pop())
               for _ in range(min(2, len(board.move_stack)))):
            return None, None, False, None
        return self.find_score(board)

    def find_score(self, board):
        """Have Stockfish score a position. Return (score, depth, done, error) so far."""
        key = board.epd()
        with self.lock:
            score, depth = self.saved.position_score(board)
            if score is not None:  # it finished just now
                return score, depth, True, None
            search = self.listings.get(key)  # "Show top moves" finds the score too
            if not search or search.done or search.error:
                search = self.scorings.get(key)
            if not search:
                search = self.scorings[key] = Listing(board, 1)
                self.stockfish.submit(search, self.finish_scoring, SCORE)
            if search.error:
                del self.scorings[key]  # so that asking again tries again
                return None, None, True, search.error
            if not search.progress:
                return None, None, False, None
            return (best_score(board, search.progress["scores"]), search.progress["depth"],
                    False, None)

    def finish_scoring(self, search):
        if search.error:
            return
        with self.lock:
            self.live.add_analysis(search.board, search.progress["depth"],
                                   search.progress["scores"], ranked=True)
            del self.scorings[search.board.epd()]

    # ---- Show top moves ----

    def listing_score(self, board):
        """The position's score, from a running "Show top moves" if nothing's saved."""
        score, _ = self.saved.position_score(board)
        listing = self.listings.get(board.epd())
        if score is None and listing and listing.progress:
            score = best_score(board, listing.progress["scores"])
        return score

    def list_top(self, board):
        """Return ({move: delta}, done, depth reached, error)."""
        key = board.epd()
        with self.lock:
            listing = self.listings.get(key)
            running = listing and not listing.done and not listing.error
            if not running and (self.saved.is_complete(board) or board.is_game_over()):
                return self.saved.top_moves(board), True, None, None
            if not listing or listing.error:
                if listing:
                    del self.listings[key]  # so that asking again tries again
                    return self.saved.top_moves(board), True, None, listing.error
                listing = self.start_listing(board)
            done, progress = listing.done, listing.progress
            depth = progress["depth"] if progress else None
            # A deeper search starts again from depth 1, so its first results are worse
            # than the first search's. Keep showing those until it's done.
            scores = listing.first if listing.first and not done else (progress or {}).get("scores")
            if not scores:
                return self.saved.top_moves(board), done, depth, None
            top = get_deltas(board, scores)
            # Once done, go by the same saved deltas as verdicts do. This search only
            # decides about moves that nothing saved settles.
            if done:
                top = {move: delta for move, delta in top.items()
                       if not self.saved.settled_delta(board, move)} | self.saved.top_moves(board)
            return best_first(top, LISTED), done, depth, None

    def wait_for_top(self, board):
        """Return {move: delta} like list_top(), once it's done."""
        while True:
            if self.here not in (None, board.epd()):  # asking again would restart it
                raise RuntimeError("That position is no longer on the board")
            moves, done, _, error = self.list_top(board)
            if error:
                raise RuntimeError(error)
            if done:
                return moves
            time.sleep(0.05)

    def start_listing(self, board, first=None):
        """List the best moves, more deeply if `first` has an earlier search's scores."""
        listing = self.listings[board.epd()] = Listing(board, LISTED)
        listing.first, listing.deeper = first, first is not None
        self.stockfish.submit(
            listing, self.finish_listing, DEEPER if listing.deeper else WAITED_FOR)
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
                self.start_listing(listing.board, first=scores)

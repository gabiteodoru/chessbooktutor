"""Decide how good moves are, and what Stockfish should search. Not a script.

Saved scores come first (see saved_scores.py). Stockfish runs only when those don't
settle it, or when you ask for its own answer. This is the only place that decides which searches to start, and
stockfish.py runs them.

"Step 5" and "step 6" below are from the list at the top of saved_scores.py.
"""

import threading
import time

from saved_scores import LISTED, SavedScores
from scores import best_first, best_score, get_deltas, round_score, rounded_delta, score_text
from stockfish import Check, Listing

# How urgent each kind of search is, most urgent first. None interrupts another.
WAITED_FOR = 0  # the opponent's move, "Show top moves", and what you ask Stockfish
CHECK = 1  # how good your move was
SCORE = 2  # a position without a score
THEIRS = 3  # how good the opponent's move was
DEEPER = 4  # settling a disagreement, which can take a while


class Judge:
    def __init__(self, config, scores, live, history, stockfish):
        rules = config["judging"]
        self.saved = SavedScores(rules, scores, live, history)
        self.good = self.saved.good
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
        for showing an earlier one. Checks of your moves stay, since the stats need
        them."""
        with self.lock:
            self.here = board.epd()
            for key, check in list(self.checks.items()):
                if check.shown_at not in (None, self.here) and self.stockfish.drop(check):
                    del self.checks[key]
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
                # Step 5, for a verdict taken from LC scores that turn out to conflict.
                # One from SF stands: it has already been checked.
                elif (not now and saved["source"] == "Lichess"
                      and self.saved.conflicts(self.saved.weigh(board, move))):
                    return self.describe_check(self.start_check(board, move))
                return self.describe(board, saved)
            if not check:
                if board.legal_moves.count() == 1:
                    return self.describe(board, self.record(key, 0, None, "only move"))
                if found := self.saved.settled_delta(board, move):
                    return self.describe(board, self.record(key, *found))
                check = self.start_check(board, move)  # step 5
            return self.describe_check(check)

    def start_check(self, board, move, first=None, shown_at=None, asked=False):
        """Have Stockfish check a move, more deeply if `first` has an earlier result.

        For an opponent's move, `shown_at` is the position after it. Those checks are
        only for showing, so they aren't put in the history. `asked` means you clicked
        for it, so you're waiting.
        """
        check = Check(board, move, rounded_delta, self.is_bad_early)
        check.first, check.deeper, check.shown_at = first, first is not None, shown_at
        self.checks[board.epd(), move.uci()] = check
        self.stockfish.submit(
            check, self.finish, DEEPER if check.deeper else WAITED_FOR if asked
            else THEIRS if shown_at else CHECK)
        return check

    def find_disputed(self, board, scores):
        """Step 6: the moves where a new search agrees with nothing saved. Call it
        before saving the search. Compares deltas, since scores can all shift. Moves
        that SF had already scored don't count, so each is settled only once."""
        return [move for move, delta in get_deltas(board, scores).items()
                if not self.saved.from_stockfish(board, move)
                and self.saved.disputed(self.saved.weigh(board, move), delta)]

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
            depth, lines = progress["depth"], progress["lines"]
            result = progress["delta"], depth, "Stockfish"
            # Step 6. If SF's best move is the disputed one, your delta can't be trusted
            # either, so that counts too.
            if not check.deeper and self.find_disputed(check.board, scores):
                self.live.add_analysis(check.board, depth, scores, lines, ranked=False)
                if check.shown_at:  # not worth a deeper search
                    del self.checks[key]
                else:
                    self.start_check(check.board, check.move, first=result)
                return
            # A first search settles only your move: a list that compares the best move
            # with others says more about it. A deeper search settles both.
            self.live.add_analysis(check.board, depth, scores, lines, ranked=False,
                                   decides=scores if check.deeper else [check.move])
            if not check.shown_at:
                self.record(key, *result)
            del self.checks[key]

    def their_delta(self, board, move):
        """How far the opponent's move was behind the best, as (delta, done).

        Ask again until it's done. Delta is None if it isn't known. Most need no search
        of their own: it's enough to have the score of your move before it, which comes
        from checking that, and of the position now, which is shown anyway.
        """
        delta = self.saved.shown_delta(board, move)
        if delta is not None:
            return delta, True
        now = board.copy()
        now.push(move)
        if not now.is_game_over():
            score, _, done, _ = self.line_score(now)  # starts a search if it's needed
            if not done:
                return None, False
            if score is None:  # Stockfish failed
                return None, True
        if board.move_stack:
            before = board.copy()
            if self.is_checking(before, before.pop()):
                return None, False
        with self.lock:
            # The searches above may have finished just now.
            delta = self.saved.shown_delta(board, move)
            if delta is not None:
                return delta, True
            check = (self.checks.get((board.epd(), move.uci()))
                     or self.start_check(board, move, shown_at=now.epd()))
            if check.error:
                del self.checks[board.epd(), move.uci()]  # so that asking again tries again
                return None, True
            return check.progress["delta"] if check.progress else None, False

    def ask_their_delta(self, board, move):
        """Like their_delta(), but only our own Stockfish's answer will do. Return
        (delta, done, error)."""
        now = board.copy()
        now.push(move)
        key = board.epd(), move.uci()
        with self.lock:
            if self.saved.from_stockfish(board, move):
                return self.saved.shown_delta(board, move), True, None
            check = (self.checks.get(key)
                     or self.start_check(board, move, shown_at=now.epd(), asked=True))
            if check.error:
                del self.checks[key]  # so that asking again tries again
                return self.saved.shown_delta(board, move), True, check.error
            return check.progress["delta"] if check.progress else None, False, None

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
                                   search.progress["scores"], search.progress["lines"],
                                   ranked=True)
            del self.scorings[search.board.epd()]

    # ---- Show top moves ----

    def listing_score(self, board):
        """The position's score, from a running "Show top moves" if nothing's saved."""
        score, _ = self.saved.position_score(board)
        listing = self.listings.get(board.epd())
        if score is None and listing and listing.progress:
            score = best_score(board, listing.progress["scores"])
        return score

    def list_top(self, board, ask=False):
        """Return ({move: delta}, done, depth reached, error). With `ask`, only our own
        Stockfish's list will do, not Lichess's."""
        key = board.epd()
        with self.lock:
            listing = self.listings.get(key)
            running = listing and not listing.done and not listing.error
            known = (self.saved.listed_by_stockfish(board) if ask
                     else self.saved.is_complete(board))
            if not running and (known or board.is_game_over()):
                return self.saved.top_moves(board), True, None, None
            if not listing or listing.error:
                if listing:
                    del self.listings[key]  # so that asking again tries again
                    return self.saved.top_moves(board), True, None, listing.error
                listing = self.start_listing(board)
            done, progress = listing.done, listing.progress
            depth = progress["depth"] if progress else None
            # A deeper search only has the disputed moves, and starts again from depth 1.
            # So keep showing the first search's results.
            scores = listing.first or (progress or {}).get("scores")
            if not scores:
                return self.saved.top_moves(board), done, depth, None
            top = get_deltas(board, scores)
            # Once done, go by the same saved deltas as verdicts do. This search's own
            # only matter for moves that nothing saved covers.
            if done:
                top = {move: delta for move, delta in top.items()
                       if not self.saved.weigh(board, move)} | self.saved.top_moves(board)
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

    def start_listing(self, board, first=None, disputed=()):
        """List the best moves. Or, if `first` has an earlier search's scores, search
        its best move and the `disputed` ones more deeply."""
        only = first and {*disputed, next(iter(best_first(get_deltas(board, first))))}
        listing = self.listings[board.epd()] = Listing(board, LISTED, only)
        listing.first, listing.disputed, listing.deeper = first, disputed, first is not None
        self.stockfish.submit(
            listing, self.finish_listing, DEEPER if listing.deeper else WAITED_FOR)
        return listing

    def finish_listing(self, listing):
        if listing.error:
            return
        with self.lock:
            board = listing.board
            depth, scores, lines = (listing.progress[k] for k in ("depth", "scores", "lines"))
            if listing.deeper:  # the end of step 6. Not ranked, as most moves are missing.
                self.live.add_analysis(
                    board, depth, scores, lines, ranked=False, decides=listing.disputed)
                return
            # Step 6, for every listed move at once.
            disputed = self.find_disputed(board, scores)
            settled = [move for move in scores if move not in disputed]
            self.live.add_analysis(board, depth, scores, lines, ranked=True, decides=settled)
            if disputed:
                self.start_listing(board, first=scores, disputed=disputed)

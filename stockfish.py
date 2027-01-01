"""Run Stockfish in the background for drill.py. Not a script.

Searches run one at a time, in order of urgency. One that has started is never
interrupted, since that would waste the work it has done.
"""

import threading

import chess
import chess.engine

from position_index import encode_mate

# Stockfish clears its memory when told it's a new game. Always naming the same one
# keeps it, which helps because most positions follow from the one before.
GAME = object()


def white_score(score):
    """A Stockfish score as stored in the index: White's view, mates near 32,000."""
    score = score.white()
    if not score.is_mate():
        return score.score()
    # Mate in 0 means the side to move is already mated.
    return encode_mate(score.mate()) if score.mate() else score.score(mate_score=32000)


class Search:
    """One background search. Read `progress`, `done` and `error` at any time."""

    def __init__(self, board):
        self.board = board.copy(stack=False)
        self.progress = None
        self.done = False
        self.error = None
        self.deeper = False  # use the limits for settling a disagreement
        self.lock = threading.Lock()
        self._stopping = False
        self._running = []

    def stop(self):
        """Give up, because the app is closing or Stockfish failed."""
        with self.lock:
            self._stopping = True
            for analysis in self._running:
                analysis.stop()

    def follow(self, engine, limit, on_info, **options):
        """Search with one engine, passing on every exact score."""
        with engine.analysis(self.board, limit, game=GAME, **options) as analysis:
            with self.lock:
                self._running.append(analysis)
                if self._stopping:
                    analysis.stop()
            for info in analysis:
                # A search that's stopped early can report a line without any moves.
                if ("score" in info and info.get("pv") and "depth" in info
                        and not info.get("lowerbound") and not info.get("upperbound")):
                    on_info(info)


class Check(Search):
    """Compare a move with the best one, searching for both side by side.

    `progress` is {depth, best, score, best_score, delta, bad, lines}, where delta is
    in centipawns, bad means it's safe to call the move bad already, and lines has the
    best move and this one, as in Listing.
    """

    def __init__(self, board, move, get_delta, is_bad):
        super().__init__(board)
        self.move = move
        self.get_delta = get_delta  # (board, best score, move's score) -> centipawns
        self.is_bad = is_bad  # (depth, delta) -> bool

    def run(self, engines, limit):
        best, mine, errors = {}, {}, []
        in_a_row = 0
        last_depth = 0

        def update():
            nonlocal in_a_row, last_depth
            for depth in sorted(d for d in best.keys() & mine.keys() if d > last_depth):
                last_depth = depth
                top_line, top_score = best[depth]
                top = top_line[0]
                # If this move is the best one, go by the search that found it.
                line, score = best[depth] if top == self.move else mine[depth]
                delta = self.get_delta(self.board, top_score, score)
                in_a_row = in_a_row + 1 if self.is_bad(depth, delta) else 0
                self.progress = {"depth": depth, "best": top, "score": score,
                                 "best_score": top_score, "delta": delta, "bad": in_a_row >= 2,
                                 "lines": {top: top_line, self.move: line}}

        def on_best(info):
            with self.lock:
                best[info["depth"]] = info["pv"], white_score(info["score"])
                update()

        def on_mine(info):
            with self.lock:
                mine[info["depth"]] = info["pv"], white_score(info["score"])
                update()

        def run_mine():
            try:
                self.follow(engines[1], limit, on_mine, root_moves=[self.move])
            except Exception as error:  # reported by the main search below
                errors.append(error)
                self.stop()

        thread = threading.Thread(target=run_mine, daemon=True)
        thread.start()
        try:
            self.follow(engines[0], limit, on_best)
        except Exception:
            self.stop()
            raise
        finally:
            thread.join()
        if errors:
            raise errors[0]


class Listing(Search):
    """List the best moves, or the best of `only` some moves, which is faster.
    `progress` is {depth, scores: {move: score}, lines: {move: [moves]}}. A line is what
    Stockfish expects with best play by both sides, starting with the move itself."""

    def __init__(self, board, lines, only=None):
        super().__init__(board)
        self.only = list(only) if only else None
        self.lines = min(lines, len(self.only or list(board.legal_moves)))

    def run(self, engines, limit):
        found = {}

        def on_info(info):
            scores, lines = found.setdefault(info["depth"], ({}, {}))
            move = info["pv"][0]
            scores[move], lines[move] = white_score(info["score"]), info["pv"]
            if len(scores) == self.lines:
                self.progress = {"depth": info["depth"], "scores": scores, "lines": lines}

        self.follow(engines[0], limit, on_info, multipv=self.lines, root_moves=self.only)


class Stockfish:
    def __init__(self, config):
        self.config = config
        self.limit = chess.engine.Limit(depth=config["depth"], time=config["seconds"])
        self.deeper_limit = chess.engine.Limit(
            depth=config["deeper_depth"], time=config["deeper_seconds"])
        self.waiting = []  # (urgency, search, function to call when done), oldest first
        self.current = None
        self.last = None  # the search before this one
        self.engines = []
        self.closed = False
        self.changed = threading.Condition()
        threading.Thread(target=self._work, daemon=True).start()

    def submit(self, search, on_done, urgency=0):
        """Queue a search. The lowest `urgency` goes first, then the newest."""
        with self.changed:
            self.waiting.append((urgency, search, on_done))
            self.changed.notify()

    def drop(self, search):
        """Forget a search if it hasn't started. Return whether it was dropped."""
        with self.changed:
            kept = [item for item in self.waiting if item[1] is not search]
            dropped = len(kept) < len(self.waiting)
            self.waiting = kept
            return dropped

    def close(self):
        with self.changed:
            self.closed = True
            self.waiting.clear()
            if self.current:
                self.current.stop()
            self.changed.notify()
        self._discard(self.engines)

    def _start_engines(self):
        while len(self.engines) < 2:
            engine = chess.engine.SimpleEngine.popen_uci(self.config["command"])
            self.engines.append(engine)
            engine.configure({"Threads": self.config["threads"], "Hash": self.config["hash_mb"]})

    def _discard(self, engines):
        for engine in engines:
            try:
                engine.close()
            except Exception as error:
                print(f"Couldn't close Stockfish: {error}")

    def _next(self):
        """Take the most urgent search off the queue, the newest if there are several."""
        at = min(range(len(self.waiting)), key=lambda i: (self.waiting[i][0], -i))
        _, search, on_done = self.waiting.pop(at)
        return search, on_done

    def _put_best_engine_first(self, search):
        """The first engine does most of the work, so pick the one that remembers more.

        After checking a move, that's the one that studied the move, since this is
        probably a position that came from it.
        """
        if isinstance(self.last, Check) and self.last.board.epd() != search.board.epd():
            self.engines.reverse()
        self.last = search

    def _work(self):
        try:
            self._start_engines()  # now, so that the first search isn't slow
        except Exception as error:  # the first search tries again
            print(f"Stockfish didn't start: {error!r}")
            self._discard(self.engines)
            self.engines = []
        while True:
            with self.changed:
                while not self.waiting and not self.closed:
                    self.changed.wait()
                if self.closed:
                    return
                search, on_done = self._next()
                self.current = search
            try:
                self._start_engines()
                self._put_best_engine_first(search)
                search.run(self.engines, self.deeper_limit if search.deeper else self.limit)
            except Exception as error:
                if self.closed:
                    return
                print(f"Stockfish failed: {error!r}")
                search.error = str(error) or type(error).__name__
                self._discard(self.engines)
                self.engines = []
            with self.changed:
                self.current = None
                if self.closed:
                    return
            if not search.progress and not search.error:
                search.error = "Stockfish found nothing"
            try:
                on_done(search)
            except Exception as error:
                print(f"Couldn't use Stockfish's result: {error!r}")
                search.error = str(error)
            search.done = True

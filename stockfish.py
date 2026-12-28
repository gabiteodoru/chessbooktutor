"""Run Stockfish in the background for drill.py. Not a script.

Searches run one at a time, newest first. A new one interrupts the current one,
which starts again later, so the move you just played is always checked first.
"""

import threading

import chess
import chess.engine

from position_index import encode_mate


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
        with self.lock:
            self._stopping = True
            for analysis in self._running:
                analysis.stop()

    def reset(self):
        self._stopping = False
        self._running = []

    def follow(self, engine, limit, on_info, **options):
        """Search with one engine, passing on every exact score."""
        with engine.analysis(self.board, limit, game=object(), **options) as analysis:
            with self.lock:
                self._running.append(analysis)
                if self._stopping:
                    analysis.stop()
            for info in analysis:
                # An interrupted search can report a line without any moves.
                if ("score" in info and info.get("pv") and "depth" in info
                        and not info.get("lowerbound") and not info.get("upperbound")):
                    on_info(info)


class Check(Search):
    """Compare a move with the best one, searching for both side by side.

    `progress` is {depth, best, score, best_score, loss, bad}, where loss is in
    centipawns and bad means it's safe to call the move bad already.
    """

    def __init__(self, board, move, get_loss, is_bad):
        super().__init__(board)
        self.move = move
        self.get_loss = get_loss  # (board, best score, move's score) -> centipawns
        self.is_bad = is_bad  # (depth, loss) -> bool

    def run(self, engines, limit):
        best, mine, errors = {}, {}, []
        in_a_row = 0
        last_depth = 0

        def update():
            nonlocal in_a_row, last_depth
            for depth in sorted(d for d in best.keys() & mine.keys() if d > last_depth):
                last_depth = depth
                top, top_score = best[depth]
                score = top_score if top == self.move else mine[depth]
                loss = self.get_loss(self.board, top_score, score)
                in_a_row = in_a_row + 1 if self.is_bad(depth, loss) else 0
                self.progress = {"depth": depth, "best": top, "score": score,
                                 "best_score": top_score, "loss": loss, "bad": in_a_row >= 2}

        def on_best(info):
            with self.lock:
                best[info["depth"]] = info["pv"][0], white_score(info["score"])
                update()

        def on_mine(info):
            with self.lock:
                mine[info["depth"]] = white_score(info["score"])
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
    """List the best moves. `progress` is {depth, scores: {move: score}}."""

    def __init__(self, board, lines):
        super().__init__(board)
        self.lines = min(lines, board.legal_moves.count())

    def run(self, engines, limit):
        found = {}

        def on_info(info):
            scores = found.setdefault(info["depth"], {})
            scores[info["pv"][0]] = white_score(info["score"])
            if len(scores) == self.lines:
                self.progress = {"depth": info["depth"], "scores": scores}

        self.follow(engines[0], limit, on_info, multipv=self.lines)


class Stockfish:
    def __init__(self, config):
        self.config = config
        self.limit = chess.engine.Limit(depth=config["depth"], time=config["seconds"])
        self.deeper_limit = chess.engine.Limit(
            depth=config["deeper_depth"], time=config["deeper_seconds"])
        self.waiting = []  # (search, function to call when done); the last runs first
        self.current = None
        self.engines = []
        self.quick = None
        self.quick_lock = threading.Lock()
        self.closed = False
        self.changed = threading.Condition()
        threading.Thread(target=self._work, daemon=True).start()
        threading.Thread(target=self._warm_up, daemon=True).start()

    def _warm_up(self):
        """Start the engine for quick picks now, so the first one isn't slow."""
        try:
            self.pick(chess.Board(), lines=1, seconds=0.01)
        except Exception as error:
            print(f"Stockfish didn't start: {error!r}")

    def submit(self, search, on_done):
        with self.changed:
            self.waiting.append((search, on_done))
            if self.current:
                self.current.stop()
            self.changed.notify()

    def pick(self, board, lines, seconds=0.15):
        """Quickly find the best few moves, as {move: score}."""
        with self.quick_lock:
            if self.closed:
                raise RuntimeError("Stockfish has been closed")
            try:
                if not self.quick:
                    self.quick = self._start(threads=2, hash_mb=32)
                infos = self.quick.analyse(
                    board, chess.engine.Limit(time=seconds), multipv=lines, game=object())
            except Exception:
                self._discard([self.quick])
                self.quick = None
                raise
        return {info["pv"][0]: white_score(info["score"]) for info in infos if info.get("pv")}

    def close(self):
        with self.changed:
            self.closed = True
            self.waiting.clear()
            if self.current:
                self.current.stop()
            self.changed.notify()
        with self.quick_lock:
            self._discard([*self.engines, self.quick])

    def _start(self, threads, hash_mb):
        engine = chess.engine.SimpleEngine.popen_uci(self.config["command"])
        engine.configure({"Threads": threads, "Hash": hash_mb})
        return engine

    def _discard(self, engines):
        for engine in engines:
            try:
                if engine:
                    engine.close()
            except Exception as error:
                print(f"Couldn't close Stockfish: {error}")

    def _work(self):
        while True:
            with self.changed:
                while not self.waiting and not self.closed:
                    self.changed.wait()
                if self.closed:
                    return
                search, on_done = self.waiting.pop()
                search.reset()
                self.current = search
            limit = self.deeper_limit if search.deeper else self.limit
            try:
                while len(self.engines) < 2:
                    self.engines.append(
                        self._start(self.config["threads"], self.config["hash_mb"]))
                search.run(self.engines, limit)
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
                finished = search.progress and search.progress["depth"] >= limit.depth
                if search._stopping and not search.error and not finished:
                    # Interrupted: goes just below the search that replaced it.
                    self.waiting.insert(max(0, len(self.waiting) - 1), (search, on_done))
                    continue
            if not search.progress and not search.error:
                search.error = "Stockfish found nothing"
            try:
                on_done(search)
            except Exception as error:
                print(f"Couldn't use Stockfish's result: {error!r}")
                search.error = str(error)
            search.done = True

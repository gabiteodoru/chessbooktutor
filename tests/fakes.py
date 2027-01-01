"""The app with fakes for everything outside it, and helpers that several test files use.

Scores, popularity, Lichess and Stockfish are faked, and files are temporary, so
the tests never use the network or change your data.
"""

import time
import tomllib

import chess

import drill
from history import History, statistics
from judging import Judge
from opponent import Explorer, Opponent
from position_index import HERE
from saved_scores import LiveCache
from stockfish import Listing

WAIT_MS = 2000  # upper limit; waits end as soon as the page is ready
TYPICAL = {"white": [0.1, 0.2], "black": [], "both": [0.1, 0.3]}


def after(*moves):
    board = chess.Board()
    for uci in moves:
        board.push_uci(uci)
    return board


def as_moves(scores):
    return {chess.Move.from_uci(uci): value for uci, value in scores.items()}


class FakeScores:
    def __init__(self):
        self.saved = {}

    def add(self, line, depth, scores):
        board = after(*line.split())
        self.saved.setdefault(board.epd(), []).append((depth, as_moves(scores)))

    def analyses(self, board):
        return self.saved.get(board.epd(), [])


class FakePopularity:
    def __init__(self):
        self.saved = {}

    def add(self, line, moves):
        self.saved[after(*line.split()).epd()] = as_moves(moves)

    def moves(self, board, bands):
        return self.saved.get(board.epd(), {})


class FakeStockfish:
    """Searches wait until a test finishes them. Those in `started` can't be dropped."""

    def __init__(self):
        self.searches, self.started = [], []

    def submit(self, search, on_done, urgency=0):
        self.searches.append((search, on_done))

    def drop(self, search):
        found = [item for item in self.searches if item[0] is search]
        if not found or search in self.started:
            return False
        self.searches.remove(found[0])
        return True

    def progress(self, **progress):
        self.searches[-1][0].progress = progress

    def finish(self, error=None, **progress):
        search, on_done = self.searches.pop()
        search.progress, search.error = {"lines": {}, **progress} if progress else None, error
        on_done(search)
        search.done = True

    def wait_for_listing(self):
        deadline = time.time() + WAIT_MS / 1000
        while not self.searches or not isinstance(self.searches[-1][0], Listing):
            assert time.time() < deadline, "no listing was started"
            time.sleep(0.01)


class FakeResponse:
    def __init__(self, status=200, moves=()):
        self.status_code = status
        self.moves = [{"uci": uci, "white": count, "draws": 0, "black": 0} for uci, count in moves]
        self.text = "<h1>Fake Lichess</h1>\n<p>Slow down</p>"

    def json(self):
        return {"moves": self.moves}


class FakeSession:
    def __init__(self):
        self.response, self.calls, self.delay = FakeResponse(429), 0, 0

    def get(self, *args, **kwargs):
        self.calls += 1
        time.sleep(self.delay)
        return self.response


class World:
    """The whole app, with fakes for everything outside it."""

    def __init__(self, folder):
        self.folder = folder
        self.config = tomllib.loads((HERE / "drill_config.toml").read_text())
        self.config["opponent"]["explorer_seconds"] = 0.1
        self.scores, self.popularity = FakeScores(), FakePopularity()
        self.stockfish, self.session = FakeStockfish(), FakeSession()
        self.build()

    def build(self):
        self.history = History(self.folder / "history.jsonl")
        self.live = LiveCache(self.folder / "live_cache.jsonl")
        self.judge = Judge(self.config, self.scores, self.live, self.history, self.stockfish)
        self.explorer = Explorer(self.config, self.live)
        self.explorer.session, self.explorer.builder_cache = self.session, {}
        self.opponent = Opponent(
            self.config, self.judge, self.popularity, self.explorer)
        self.app = drill.create_app(self.config, self.judge, self.opponent, self.history,
                                    TYPICAL, self.folder / "settings.json")

    def events(self, kind):
        return [e for e in self.history.snapshot() if e["type"] == kind]


def verdict(world, line, uci):
    board = after(*line.split())
    return world.judge.verdict(board, chess.Move.from_uci(uci))


def play(world, line, moves, by=None, color="white"):
    """Log a line. `by` gives how some of the opponent's moves were chosen."""
    board = chess.Board()
    for i, uci in enumerate(moves.split()):
        mine = (i % 2 == 0) == (color == "white")
        position = board.epd()
        board.push_uci(uci)
        world.history.add(
            "move", line=line, color=color, moves=" ".join(m.uci() for m in board.move_stack),
            move=uci, position=position, by="me" if mine else (by or {}).get(i, "popular"))


def stats(world, **options):
    for position, uci in world.history.unjudged():
        world.judge.verdict(chess.Board(f"{position} 0 1"), chess.Move.from_uci(uci))
    config = world.config
    return statistics(
        world.history, config["judging"]["good"], config["stats"], TYPICAL, **options)

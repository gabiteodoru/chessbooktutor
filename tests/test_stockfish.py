"""Tests for the search queue, and for the real Stockfish."""

import threading
import time

import chess
import pytest

from fakes import after, verdict
from stockfish import Check, Listing, Search, Stockfish


class SlowSearch(Search):
    """Runs until a test lets it finish."""

    def __init__(self, name, ran):
        super().__init__(chess.Board())
        self.name, self.ran = name, ran
        self.started, self.release = threading.Event(), threading.Event()

    def run(self, engines, limit):
        self.ran.append(self.name)
        self.started.set()
        assert self.release.wait(5)
        self.progress = {"depth": 20}


@pytest.fixture
def queue(world, monkeypatch):
    monkeypatch.setattr(Stockfish, "_start_engines", lambda self: None)
    queue = Stockfish(world.config["stockfish"])
    yield queue
    queue.close()


def test_searches_run_by_urgency_and_are_never_interrupted(queue):
    ran, finished = [], []
    first = SlowSearch("first", ran)
    queue.submit(first, finished.append, urgency=3)
    assert first.started.wait(5)
    later = {name: SlowSearch(name, ran) for name in ("old", "new", "urgent", "dropped")}
    for name, urgency in [("old", 1), ("new", 1), ("urgent", 0), ("dropped", 0)]:
        later[name].release.set()
        queue.submit(later[name], finished.append, urgency)
    assert not first._stopping
    assert queue.drop(later["dropped"])
    assert not queue.drop(first)  # it has started
    first.release.set()
    deadline = time.time() + 5
    while len(finished) < 4 and time.time() < deadline:
        time.sleep(0.01)
    assert ran == ["first", "urgent", "new", "old"]


def test_engine_that_studied_your_move_goes_first_next(queue):
    first, second = object(), object()
    queue.engines = [first, second]
    start, next_position = chess.Board(), after("e2e4", "e7e5")

    def leader(search):
        queue._put_best_engine_first(search)
        return queue.engines[0]

    def check(board, uci):
        return Check(board, chess.Move.from_uci(uci), None, None)

    assert leader(check(start, "d2d4")) is first
    assert leader(check(start, "e2e4")) is first  # another try in the same position
    assert leader(Listing(next_position, 1)) is second
    assert leader(check(next_position, "g1f3")) is second


def test_real_stockfish(world):
    config = {**world.config["stockfish"], "depth": 12, "threads": 1, "hash_mb": 16}
    engine = Stockfish(config)
    try:
        world.stockfish = engine
        world.build()
        lines = [("e2e4 e7e5", "d1g4"), ("e2e4 a7a6", "d2d4")]
        for line, uci in lines:
            verdict(world, line, uci)
        deadline = time.time() + 20
        while time.time() < deadline:
            found = [verdict(world, line, uci) for line, uci in lines]
            if all(f["state"] != "checking" for f in found):
                break
            time.sleep(0.05)
        assert [(f["state"], f["level"]) for f in found] == [("done", "bad"), ("done", "good")]
        board = after("d2d4", "d7d5")
        move, by = world.opponent.pick(board)
        assert by == "stockfish"
        assert 0 <= world.judge.saved.shown_delta(board, move) <= world.judge.good
        # Every move with a score has its line.
        searched = [after(*line.split()) for line, _ in lines] + [board]
        for position in searched:
            found = world.live.analyses(position)
            assert found
            for analysis in found:
                assert analysis.lines.keys() == analysis.scores.keys()
                for first, line in analysis.lines.items():
                    assert line[0] == first
                    position.variation_san(line)  # fails if a move is illegal
        assert any(len(line) > 1 for a in found for line in a.lines.values())
    finally:
        engine.close()

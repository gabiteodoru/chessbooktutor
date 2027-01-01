# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "flask", "numpy", "requests", "python-dotenv", "pytest", "playwright"]
# ///
"""Tests for the drill app, most of them in a browser.

Run with: uv run tests/test_drill.py
First time only: uv run --with playwright playwright install chromium-headless-shell

Scores, popularity, Lichess and Stockfish are faked, and files are temporary, so
these never use the network or change your data.
"""

import json
import random
import sys
import threading
import time
import tomllib
from pathlib import Path

import chess
import pytest
from chess.engine import Cp, Mate, PovScore
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drill
from history import History, first_tries, statistics
from judging import Judge
from move_tools import read_moves
from move_words import name_move
from opponent import Explorer, Opponent
from position_index import HERE
from saved_scores import LiveCache
from scores import score_text, white_score
from stockfish import Check, Listing, Search, Stockfish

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


@pytest.fixture
def world(tmp_path):
    random.seed(1)
    world = World(tmp_path)
    # 1. e4 e5 is the only line with a reply; f3 is bad and h4 isn't listed.
    world.scores.add("", 40, {"e2e4": 20, "d2d4": 18, "g1f3": 15, "b1c3": -5, "f2f3": -60})
    world.scores.add("e2e4", 40, {"e7e5": 20, "c7c5": 30, "a7a6": 80})
    world.scores.add("e2e4 e7e5", 40, {"g1f3": 20, "b1c3": 10, "d1h5": -30})
    world.popularity.add("e2e4", {"e7e5": 200})
    world.config["opponent"]["popular_share"] = 1
    return world


# ---- Judging ----

def verdict(world, line, uci):
    board = after(*line.split())
    return world.judge.verdict(board, chess.Move.from_uci(uci))


@pytest.mark.parametrize("uci, level, delta", [
    ("e2e4", "good", 0), ("b1c3", "good", 0.3), ("f2f3", "bad", 0.8)])
def test_saved_scores_settle_it(world, uci, level, delta):
    found = verdict(world, "", uci)
    assert (found["state"], found["level"], found["delta"]) == ("done", level, delta)
    assert not world.stockfish.searches


def test_delta_is_from_the_movers_side(world):
    assert verdict(world, "e2e4", "a7a6")["delta"] == 0.6


@pytest.mark.parametrize("score, delta, level", [(-150, 170, "bad"), (10, 10, "good")])
def test_unlisted_move_is_not_called_bad_until_stockfish_says_so(world, score, delta, level):
    found = verdict(world, "", "h2h4")
    assert (found["state"], found["level"], found["delta"]) == ("checking", None, None)
    result = {"best": chess.Move.from_uci("e2e4"), "best_score": 20, "score": score, "delta": delta}
    world.stockfish.progress(depth=8, bad=False, **result)
    found = verdict(world, "", "h2h4")  # updates live
    assert (found["level"], found["depth"], found["delta"]) == (None, 8, delta / 100)
    world.stockfish.finish(depth=20, bad=level == "bad", **result)
    found = verdict(world, "", "h2h4")
    assert (found["state"], found["level"], found["delta"]) == ("done", level, delta / 100)
    # The arrows agree with the verdict.
    top = {move.uci(): delta for move, delta in world.judge.list_top(chess.Board())[0].items()}
    assert top.get("h2h4") == (delta if level == "good" else None)
    assert top["f2f3"] == 80  # bad, but listed


def test_old_guesses_are_checked_again(world):
    play(world, "a", "h2h4")
    world.history.add_verdict({"position": chess.Board().epd(), "move": "h2h4", "loss": 80,
                               "at_least": True, "depth": 20, "source": "Lichess"})
    world.build()  # as after a restart
    assert world.history.unjudged() == [(chess.Board().epd(), "h2h4")]
    assert verdict(world, "", "h2h4")["state"] == "checking"


@pytest.mark.parametrize("delta, level", [(34, "good"), (35, "bad")])
def test_stockfish_settles_the_rest_and_it_is_kept(world, delta, level):
    assert verdict(world, "a2a3", "a7a5")["state"] == "checking"
    assert verdict(world, "a2a3", "a7a5")["state"] == "checking"
    assert len(world.stockfish.searches) == 1
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e7e5"), best_score=0,
                           score=delta, delta=delta, bad=False)
    world.build()  # as after a restart
    found = verdict(world, "a2a3", "a7a5")
    assert (found["state"], found["level"]) == ("done", level)
    # A good move joins the opponent's pool.
    pool = [m.uci() for m in world.judge.saved.good_moves(after("a2a3"))]
    assert ("a7a5" in pool) == (level == "good")


@pytest.mark.parametrize("score, state", [(10, "done"), (35, "checking"), (60, "done")])
def test_close_call_between_two_analyses_goes_to_stockfish(world, score, state):
    world.scores.add("a2a3", 40, {"e7e5": 0})
    world.scores.add("a2a3 a7a5", 40, {"e2e4": score})
    assert verdict(world, "a2a3", "a7a5")["state"] == state


def test_shallow_scores_are_not_trusted(world):
    world.scores.add("a2a3", 12, {"e7e5": 0, "a7a5": 90})
    assert verdict(world, "a2a3", "a7a5")["level"] is None


def top_after_a3(world):
    moves, done, *_ = world.judge.list_top(after("a2a3"))
    return {move.uci(): delta for move, delta in moves.items()}, done


@pytest.mark.parametrize("depth", [20, 15])  # 15 is too shallow to be used later
def test_top_moves_match_verdicts_once_the_search_is_done(world, depth):
    world.scores.add("a2a3", 48, {"e7e5": 0, "d7d5": 10})  # too short to be complete
    assert top_after_a3(world) == ({"e7e5": 0, "d7d5": 10}, False)
    # Falling far behind at one depth doesn't remove a move.
    world.stockfish.progress(depth=9, scores=as_moves({"e7e5": 0, "d7d5": 50, "g8f6": 90}))
    assert top_after_a3(world) == ({"e7e5": 0, "d7d5": 50, "g8f6": 90}, False)
    # Stockfish scores everything higher, which isn't a disagreement.
    world.stockfish.finish(depth=depth, scores=as_moves({"d7d5": 40, "e7e5": 50, "g8f6": 60}))
    assert top_after_a3(world) == ({"e7e5": 0, "d7d5": 10, "g8f6": 20}, True)
    assert not world.stockfish.searches
    assert verdict(world, "a2a3", "d7d5")["delta"] == 0.1


def test_listing_that_disagrees_is_settled_by_a_deeper_search(world):
    world.scores.add("a2a3", 48, {"e7e5": 0, "d7d5": 10})
    assert verdict(world, "a2a3", "d7d5")["delta"] == 0.1
    top_after_a3(world)
    world.stockfish.finish(depth=20, scores=as_moves({"e7e5": 0, "g8f6": 10, "d7d5": 50}))
    assert world.stockfish.searches[-1][0].deeper
    world.stockfish.progress(depth=2, scores=as_moves({"g8f6": 0, "h7h6": 10, "a7a6": 20}))
    # Still the first search's moves.
    assert top_after_a3(world) == ({"e7e5": 0, "g8f6": 10, "d7d5": 50}, False)
    # Only the best move and the disputed one are searched again.
    assert set(world.stockfish.searches[-1][0].only) == set(as_moves({"e7e5": 0, "d7d5": 0}))
    world.stockfish.finish(depth=25, scores=as_moves({"e7e5": 0, "d7d5": 60}))
    assert not world.stockfish.searches
    assert top_after_a3(world) == ({"e7e5": 0, "g8f6": 10, "d7d5": 60}, True)
    world.build()  # as after a restart
    found = verdict(world, "a2a3", "d7d5")  # replaces the earlier verdict
    assert (found["level"], found["delta"]) == ("bad", 0.6)


@pytest.mark.parametrize("error, delta", [(None, 0.2), ("crashed", 0.5)])
def test_check_that_disagrees_is_settled_by_a_deeper_search(world, error, delta):
    world.scores.add("a2a3", 48, {"e7e5": 0, "d7d5": 30})
    verdict(world, "a2a3", "g8f6")
    best = chess.Move.from_uci("d7d5")  # 0.3 behind in the saved list
    world.stockfish.finish(depth=20, best=best, best_score=0, score=50, delta=50, bad=True)
    assert verdict(world, "a2a3", "g8f6")["state"] == "checking"
    if error:
        world.stockfish.finish(error=error)
    else:
        world.stockfish.finish(depth=25, best=best, best_score=0, score=20, delta=20, bad=False)
    found = verdict(world, "a2a3", "g8f6")
    assert (found["state"], found["delta"]) == ("done", delta)


def add_evidence(world, direct, pair, pair_depth=33):
    """After 1. a3, e5 is best. d6 isn't in the deepest list, only in a shallower one."""
    world.scores.add("a2a3", 42, {"e7e5": 0, "d7d5": 10})
    world.scores.add("a2a3", 24, {"e7e5": 0, "d7d6": direct})
    world.scores.add("a2a3 d7d6", pair_depth, {"e2e4": pair})


@pytest.mark.parametrize("direct, pair, pair_depth, delta", [
    (20, 10, 33, 0.1),  # the pair is deeper
    (20, 10, 24, 0.2),  # equally deep, so the direct one counts
    (60, 50, 33, 0.5)])
def test_deeper_evidence_counts(world, direct, pair, pair_depth, delta):
    add_evidence(world, direct, pair, pair_depth)
    found = verdict(world, "a2a3", "d7d6")
    assert (found["state"], found["delta"]) == ("done", delta)


@pytest.mark.parametrize("direct, pair", [(50, 20), (40, 30), (90, 60)])
def test_conflicting_evidence_is_settled_by_stockfish(world, direct, pair):
    add_evidence(world, direct, pair)
    board, d6 = after("a2a3"), chess.Move.from_uci("d7d6")
    assert world.judge.saved.shown_delta(board, d6) == pair  # meanwhile, the deeper one
    assert verdict(world, "a2a3", "d7d6")["state"] == "checking"
    # It agrees with the shallower one, which is enough.
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e7e5"), best_score=0,
                           score=direct, delta=direct, bad=False)
    assert not world.stockfish.searches
    world.build()  # as after a restart
    assert verdict(world, "a2a3", "d7d6")["delta"] == direct / 100
    assert world.judge.saved.shown_delta(board, d6) == direct
    # The check didn't settle anything about the best move.
    assert world.judge.saved.weigh(board, chess.Move.from_uci("e7e5"))[0].depth == 42


def test_listing_settles_conflicts_where_it_agrees_with_one_side(world):
    add_evidence(world, 30, 0)  # no list reaches past 0.3, so there's a search
    world.judge.list_top(after("a2a3"))
    world.stockfish.finish(depth=20, scores=as_moves({"e7e5": 0, "d7d5": 10, "d7d6": 20}))
    assert not world.stockfish.searches
    assert verdict(world, "a2a3", "d7d6")["delta"] == 0.2


def test_old_verdict_from_conflicting_scores_is_checked_again(world):
    add_evidence(world, 50, 20)
    key = {"position": after("a2a3").epd(), "move": "d7d6", "loss": 50, "depth": 24}
    world.history.add_verdict({**key, "source": "Stockfish"})
    assert verdict(world, "a2a3", "d7d6")["state"] == "done"
    world.history.add_verdict({**key, "source": "Lichess"})
    assert verdict(world, "a2a3", "d7d6")["state"] == "checking"


def test_older_cache_entries_settle_every_move_they_have(world):
    add_evidence(world, 50, 20)
    world.live.path.write_text(json.dumps({
        "kind": "scores", "position": after("a2a3").epd(), "depth": 25, "ranked": True,
        "decides": True, "scores": {"e7e5": 0, "d7d6": 40}}) + "\n")
    world.build()
    assert verdict(world, "a2a3", "d7d6")["delta"] == 0.4


def check_with_lines(world):
    """Finish a check of 1. a3 a5 and return the lines it found."""
    lines = {line[0]: line for line in (
        [chess.Move.from_uci(uci) for uci in text.split()]
        for text in ("e7e5 e2e4 g8f6", "a7a5 d2d4"))}
    verdict(world, "a2a3", "a7a5")
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e7e5"), best_score=0,
                           score=20, delta=20, bad=False, lines=lines)
    return lines


def list_with_lines(world):
    """Finish "Show top moves" after 1. a3 and return the lines it found."""
    board = after("a2a3")
    world.judge.list_top(board)
    lines = {move: [move, chess.Move.from_uci("d2d4")]
             for move in list(board.legal_moves)[:8]}
    world.stockfish.finish(depth=20, scores={move: 10 * i for i, move in enumerate(lines)},
                           lines=lines)
    return lines


def score_with_lines(world):
    """Finish scoring the position after 1. a3 and return the line it found."""
    world.judge.find_score(after("a2a3"))
    move = chess.Move.from_uci("e7e5")
    lines = {move: [move, chess.Move.from_uci("e2e4")]}
    world.stockfish.finish(depth=20, scores={move: 0}, lines=lines)
    return lines


@pytest.mark.parametrize("search", [check_with_lines, list_with_lines, score_with_lines])
def test_lines_are_saved(world, search):
    lines = search(world)
    world.build()  # as after a restart
    assert [a.lines for a in world.live.analyses(after("a2a3"))] == [lines]


def test_older_cache_entries_have_no_lines(world):
    world.live.path.write_text(json.dumps({
        "kind": "scores", "position": after("a2a3").epd(), "depth": 25, "ranked": True,
        "decides": [], "scores": {"e7e5": 0}}) + "\n")
    world.build()
    assert [a.lines for a in world.live.analyses(after("a2a3"))] == [{}]


def test_mates():
    assert [score_text(s) for s in (31997, -31998, 25, None)] == ["#3", "#-2", "+0.3", None]


@pytest.mark.parametrize("score, ours", [
    (Cp(30), -30), (Mate(3), -31997), (Mate(-2), 31998), (Mate(0), 32000)])
def test_stockfish_scores_become_whites_view(score, ours):
    assert white_score(PovScore(score, chess.BLACK)) == ours


# ---- The opponent ----

def test_popular_and_good_moves(world):
    world.popularity.add("e2e4", {"b8c6": 200})
    board = after("e2e4")
    assert world.opponent.pick(board) == (chess.Move.from_uci("b8c6"), "popular")
    world.config["opponent"]["popular_share"] = 0
    picks = {world.opponent.pick(board) for _ in range(50)}
    assert picks == {(chess.Move.from_uci(uci), "good") for uci in ("e7e5", "c7c5")}


def test_explorer_is_asked_once_when_games_are_few(world):
    world.popularity.add("e2e4", {"b8c6": 30})
    world.session.response = FakeResponse(moves=[("g8f6", 500)])
    for _ in range(3):
        assert world.opponent.pick(after("e2e4")) == (chess.Move.from_uci("g8f6"), "popular")
        world.build()  # the answer is on disk
    assert world.session.calls == 1


def test_without_the_explorer(world, capsys):
    board = after("e2e4")
    world.popularity.add("e2e4", {"b8c6": 30})  # enough to use
    assert world.opponent.pick(board)[1] == "popular"
    world.popularity.add("e2e4", {"b8c6": 5})  # too few, so good moves
    assert world.opponent.pick(board)[1] == "good"
    assert world.session.calls == 1  # no more requests for a while after a 429
    assert "HTTP 429: 'Fake Lichess Slow down'" in capsys.readouterr().out


def test_slow_explorer_is_not_waited_for_but_is_saved(world):
    world.popularity.add("e2e4", {})
    world.session.response, world.session.delay = FakeResponse(moves=[("g8f6", 500)]), 0.3
    assert world.opponent.pick(after("e2e4"))[1] == "good"
    time.sleep(0.4)
    assert world.opponent.pick(after("e2e4"))[1] == "popular"
    assert world.session.calls == 1


# ---- Statistics ----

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


def test_only_the_first_try_counts(world):
    play(world, "a", "f2f3")
    play(world, "a", "e2e4 e7e5 g1f3")  # took it back and tried again
    play(world, "b", "e2e4 e7e5 g1f3")
    first, second = stats(world)["numbers"]
    assert (first["tries"], first["bad"], first["delta"]) == (2, 1, 0.4)
    assert (second["tries"], second["bad"], second["delta"]) == (2, 0, 0)
    assert first["total"] == second["total"] == 0.4
    assert (first["typical"], second["typical"]) == (0.1, 0.4)


def test_looking_first_is_a_miss_but_looking_after_is_not(world):
    start = {"color": "white", "moves": "", "position": chess.Board().epd()}
    world.history.add("help", line="a", **start)
    play(world, "a", "e2e4")
    play(world, "b", "e2e4")
    world.history.add("help", line="b", **start)
    row = stats(world)["numbers"][0]
    assert (row["helped"], row["bad"], row["delta"]) == (1, 0, 0.5)  # 1 pawn and 0


def test_after_a_takeback_neither_looking_nor_a_worse_move_costs_more(world):
    start = {"color": "white", "moves": "", "position": chess.Board().epd()}
    play(world, "a", "b1c3")
    world.history.add("takeback", line="a", color="white", moves="")
    world.history.add("help", line="a", **start)
    play(world, "a", "f2f3")
    row = stats(world)["numbers"][0]
    assert (row["tries"], row["helped"], row["bad"], row["delta"]) == (1, 0, 0, 0.3)


def test_blunders_are_capped_but_counted(world):
    play(world, "a", "g2g4")
    play(world, "b", "e2e4")
    world.history.add_verdict({"position": chess.Board().epd(), "move": "g2g4", "loss": 900,
                               "at_least": False, "depth": 20, "source": "test"})
    row = stats(world)["numbers"][0]
    assert (row["delta"], row["big"]) == (1, 1)


def test_only_the_latest_tries_count_by_move_number(world):
    play(world, "old", "f2f3")
    for i in range(50):
        play(world, f"a{i}", "e2e4")
    assert stats(world)["numbers"][0]["delta"] == 0


def test_moves_after_a_chosen_one_are_separate(world):
    play(world, "a", "e2e4 e7e5 g1f3", by={1: "chosen"})
    found = stats(world)
    assert [row["tries"] for row in found["numbers"]] == [1]
    assert {g["name"]: g["tries"] for g in found["groups"]}["After moves you chose"] == 1


def test_groups_and_costly_positions(world):
    play(world, "a", "e2e4 e7e5 d1h5", by={1: "good"})
    play(world, "b", "e2e4 e7e5 g1f3")
    found = stats(world)
    groups = {g["name"]: (g["delta"], g["tries"]) for g in found["groups"]}
    assert groups["After good moves"] == (0.5, 1)
    assert groups["After popular moves"] == (0, 1)
    assert groups["Positions new to you"] == (0.25, 2)
    assert groups["Positions seen before"] == (0, 2)
    assert [(c["moves"], c["delta"], c["tries"]) for c in found["costly"]] == [
        ("1. e4 e5", 0.25, 2)]
    assert stats(world, color="black")["numbers"] == []


def test_replaying_a_taken_back_move_keeps_what_followed(world):
    play(world, "a", "e2e4 e7e5", by={1: "chosen"})
    play(world, "a", "e2e4")
    world.history.add("redo", line="a", color="white", moves="e2e4 e7e5")
    board = after("e2e4", "e7e5")
    world.history.add("move", line="a", color="white", moves="e2e4 e7e5 g1f3", move="g1f3",
                      position=board.epd(), by="me")
    assert first_tries(world.history.snapshot())[-1]["steered"]


# ---- In the browser ----

@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(timeout=10_000)
        yield browser
        browser.close()


class Page:
    def __init__(self, page):
        self.page = page

    def settle(self, ply):
        self.page.wait_for_function("n => ply === n && position !== null", arg=ply)
        self.page.evaluate("logged")  # waits until the history is saved

    def drag(self, start, end):
        points = []
        for square in (start, end):
            box = self.page.locator(f"#board .square-{square}").bounding_box()
            points.append((box["x"] + box["width"] / 2, box["y"] + box["height"] / 2))
        self.page.mouse.move(*points[0])
        self.page.mouse.down()
        self.page.mouse.move(*points[1], steps=3)
        self.page.mouse.up()

    def play(self, *moves):
        """Play moves for both sides, with "Choose opponent move" on."""
        for uci in moves:
            ply = self.page.evaluate("ply")
            self.drag(uci[:2], uci[2:])
            self.settle(ply + 1)

    def wait_text(self, selector, text):
        self.page.wait_for_function(
            "([s, t]) => document.querySelector(s).textContent.includes(t)", arg=[selector, text])

    def moves(self):
        return self.page.evaluate("moves.slice(0, ply)")


@pytest.fixture
def ui(browser, world):
    server = make_server("127.0.0.1", 0, world.app, threaded=True)
    # Check often whether to stop, so that shutdown() is quick.
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    page = browser.new_page()
    page.set_default_timeout(WAIT_MS)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"http://127.0.0.1:{server.server_port}")
    ui = Page(page)
    ui.settle(0)
    yield ui
    page.close()
    server.shutdown()
    assert errors == []


@pytest.fixture
def choosing(ui):
    ui.page.check("#choose")
    ui.settle(0)
    return ui


def test_illegal_move_is_rejected(ui):
    ui.drag("e2", "e5")
    assert ui.moves() == []


@pytest.mark.parametrize("color, in_check, exposed", [
    ("black", "You're in check.", "That would leave your king in check."),
    ("white", "The opponent is in check.", "That would leave the opponent's king in check.")])
def test_refused_because_of_check(choosing, world, color, in_check, exposed):
    """Black is to move, as you or as the opponent whose moves you choose."""
    page = choosing.page

    def refuse(start, end, message):
        before = choosing.moves()
        choosing.drag(start, end)
        page.wait_for_function("t => refused === t", arg=message)
        assert page.locator("#turn .bad").all_inner_texts() == ([message] if message else [])
        page.wait_for_function("s => board.position()[s]", arg=start)
        assert choosing.moves() == before

    page.check(f"input[value={color}]")
    choosing.settle(0)
    choosing.play("e2e4", "e7e5", "g1f3", "g8f6", "f1c4", "f6e4", "d1e2", "d7d5", "f3e5",
                  "e4f6", "c4b5", "c7c6")
    assert page.locator("#overlay .check").count() == 0
    choosing.play("e5c6")  # discovered check from the queen
    assert page.locator("#overlay .check").count() == 1
    logged = len(world.events("move"))
    refuse("b7", "c6", in_check)
    # Picking up another piece clears it, and putting it back isn't a refused move.
    refuse("a7", "a7", "")
    refuse("b7", "c6", in_check)
    assert len(world.events("move")) == logged
    choosing.play("f8e7")
    assert page.locator("#turn .bad").count() == page.locator("#overlay .check").count() == 0
    choosing.play("a2a3")
    refuse("e7", "d6", exposed)  # pinned
    refuse("a8", "b6", "")  # rooks don't move like that


def test_only_the_side_to_move_can_be_dragged(choosing):
    drag = "([square, piece]) => onDragStart(square, piece)"
    assert choosing.page.evaluate(drag, ["a1", "wR"])  # though it has no legal moves
    assert not choosing.page.evaluate(drag, ["e7", "bP"])
    choosing.play("f2f3", "e7e5", "g2g4", "d8h4")
    assert not choosing.page.evaluate(drag, ["e1", "wK"])  # the game is over


def test_opponent_replies_and_it_is_logged(ui, world):
    ui.drag("e2", "e4")
    ui.settle(2)
    assert ui.moves() == ["e2e4", "e7e5"]
    ui.wait_text("#verdict", "1. e4: best move.")
    ui.wait_text("#score", "+0.2")
    ui.page.click("#prev")  # undoes the reply and your move
    ui.settle(0)
    ui.page.click("#next")
    ui.settle(2)
    assert [(e["move"], e["by"]) for e in world.events("move")] == [
        ("e2e4", "me"), ("e7e5", "popular")]
    assert world.events("takeback")[0]["moves"] == ""
    assert world.events("redo")[0]["moves"] == "e2e4 e7e5"


def test_opponent_plays_on_after_a_bad_move(ui, world):
    world.popularity.add("f2f3", {"e7e5": 200})
    ui.drag("f2", "f3")
    ui.settle(2)
    ui.wait_text("#verdict", "1. f3: 0.8 behind the best move.")
    assert ui.page.locator("#verdict.bad").count() == 1  # red


def test_live_progress_then_late_verdict(ui, world):
    world.popularity.add("e2e4", {"c7c6": 200})
    world.popularity.add("e2e4 c7c6 a2a3", {"d7d5": 200})
    world.popularity.add("e2e4 c7c6 a2a3 d7d5 e4d5", {"c6d5": 200})
    best = chess.Move.from_uci("d2d4")
    ui.drag("e2", "e4")
    ui.settle(2)
    ui.drag("a2", "a3")
    ui.settle(4)
    ui.wait_text("#verdict", "Checking 2. a3")
    world.stockfish.progress(depth=9, best=best, best_score=30, score=5, delta=25, bad=False)
    ui.wait_text("#search", "Depth 9: +0.1, 0.3 behind the best move")
    world.scores.add("e2e4 c7c6 a2a3 d7d5", 40, {"e4d5": 0})
    world.scores.add("e2e4 c7c6 a2a3 d7d5 e4d5 c6d5", 40, {"d2d4": 0})
    ui.drag("e4", "d5")  # play on before it's finished
    ui.settle(6)
    ui.wait_text("#verdict", "3. exd5: best move.")
    world.stockfish.finish(depth=20, best=best, best_score=30, score=-90, delta=120, bad=True)
    ui.wait_text("#late", "2. a3: 1.2 behind the best move.")
    ui.page.click("#late button")
    ui.settle(2)
    assert ui.moves() == ["e2e4", "c7c6"]


def test_bad_move_is_flagged_early_and_not_repeated(choosing, world):
    choosing.play("e2e4", "c7c6", "a2a3")
    best = chess.Move.from_uci("d2d4")
    world.stockfish.progress(depth=12, best=best, best_score=30, score=-100, delta=130, bad=True)
    choosing.wait_text("#verdict", "2. a3: 1.3 behind the best move so far.")
    assert choosing.page.locator("#verdict.bad").count() == 1
    choosing.play("d7d5", "e4d5")
    choosing.wait_text("#verdict", "Checking 3. exd5")
    assert choosing.page.locator("#late button").count() == 0


def test_stockfish_failure_is_reported(choosing, world):
    choosing.play("e2e4", "a7a6", "d2d4")
    world.stockfish.finish(error="crashed")
    choosing.wait_text("#verdict", "Couldn't check 2. d4.")


@pytest.mark.parametrize("depth", [20, 15])  # 15 is what it reached when time ran out
def test_stockfish_picks_when_nothing_is_saved_and_its_scores_are_kept(ui, world, depth):
    world.config["opponent"]["popular_share"] = 0
    ui.drag("a2", "a3")
    world.stockfish.wait_for_listing()
    # One move is a tenth behind the best, and the other is bad.
    random.seed(1)
    world.stockfish.finish(depth=depth, scores=as_moves({"g8f6": 10, "e7e5": 20, "a7a6": 90}))
    ui.settle(2)
    reply = ui.moves()[1]
    ui.wait_text("#last-move", {"g8f6": "1... Nf6: 0, too few games",
                                "e7e5": "1... e5: -0.1, too few games"}[reply])
    assert world.events("move")[-1]["by"] == "stockfish"


def test_opponent_without_moves_reports_it_and_lets_you_move(ui, world):
    ui.drag("a2", "a3")
    world.stockfish.wait_for_listing()
    world.stockfish.finish(error="crashed")
    ui.wait_text("#turn", "Stockfish isn't working")
    ui.play("e7e5")
    assert ui.moves() == ["a2a3", "e7e5"]


def test_show_top_moves(ui, world):
    ui.page.click("#top")
    ui.page.wait_for_function("best?.done")
    texts = ui.page.locator("#overlay .label text").all_text_contents()
    assert texts == ["0", "0", "0", "-0.3", "-0.8"]
    assert len(world.events("help")) == 1
    line = ui.page.locator("#overlay .arrow line").first
    assert line.get_attribute("y1") == "6.5"
    # The overlay has to sit exactly on the squares.
    square = ui.page.locator("#board .square-a8").bounding_box()
    overlay = ui.page.locator("#overlay").bounding_box()
    assert abs(square["x"] - overlay["x"]) < 1 and abs(square["y"] - overlay["y"]) < 1
    assert abs(square["width"] * 8 - overlay["width"]) < 1
    ui.drag("e2", "e4")
    ui.settle(2)
    assert ui.page.locator("#overlay .label").count() == 0


def test_show_top_moves_with_stockfish(ui, world):
    ui.page.check("#choose")
    ui.play("e2e4", "a7a6")
    ui.page.click("#top")
    ui.wait_text("#turn", "Looking for top moves")
    ui.page.wait_for_timeout(200)
    world.stockfish.finish(depth=20, scores=as_moves({"d2d4": 60, "g1f3": 50, "a2a3": 10}))
    ui.page.wait_for_function("best?.done")
    assert ui.page.locator("#overlay .label").count() == 3


@pytest.mark.parametrize("line, captured, lead", [
    ("e2e4 a7a6 e4e5 d7d5 e5d6", ["bP"], 1),  # en passant
    ("a2a4 b7b5 a4b5 a7a6 b5a6 c8b7 a6b7 h7h6 b7a8q", ["bP", "bP", "bB", "bR"], 18)])
def test_captures_from_the_moves(world, line, captured, lead):
    found = world.app.test_client().post("/api/position", json={"moves": line.split()}).get_json()
    assert (found["captured"], found["lead"]) == (captured, lead)


def test_reading_moves_with_a_pass():
    board = read_moves(["e2e4", "0000", "d1h5"])
    assert board.fen().split()[:2] == ["rnbqkbnr/pppppppp/8/7Q/4P3/8/PPPP1PPP/RNB1KBNR", "b"]
    for illegal in (["e2e5"], ["e2e4", "f7f6", "d1h5", "0000"]):  # the last is a pass in check
        with pytest.raises(ValueError):
            read_moves(illegal)


def test_move_names():
    board = chess.Board()
    assert name_move(board, chess.Move.from_uci("g1f3")) == "1. Nf3"
    board.push_san("e4")
    assert name_move(board, chess.Move.from_uci("b8c6")) == "1... Nc6"
    assert name_move(board, chess.Move.null()) == "1... (pass)"


def test_captured_pieces(choosing):
    page = choosing.page
    before = page.locator("#board").bounding_box()
    choosing.play("e2e4", "d7d5", "e4d5", "d8d5", "b1c3", "d5g2", "f1g2", "c7c5", "g2b7")
    mine, theirs = page.locator("#my-captures"), page.locator("#their-captures")

    def shown(box):
        return box.locator("img").evaluate_all("all => all.map(i => i.alt)"), box.inner_text()

    assert shown(mine) == (["bQ", "bP"], "×2\n+9")
    assert shown(theirs) == (["wP"], "×2")
    assert page.locator("#board").bounding_box() == before
    # Yours end at the bottom of the board, even though the panel is taller.
    box = mine.bounding_box()
    assert abs(box["y"] + box["height"] - before["y"] - before["height"]) < 1
    page.click("#prev")
    choosing.settle(8)
    assert shown(mine) == (["bQ", "bP"], "+8")
    page.click("#new")
    choosing.settle(0)
    assert shown(mine) == shown(theirs) == ([], "")


def test_arrow_colors(ui):
    colors = ui.page.evaluate("[0, 0.1, 0.2, 0.3, 0.4, 0.7, 1, 3, null].map(deltaColor)")
    assert colors[:4] == ui.page.evaluate("GREENS")
    assert colors[4:] == ["hsl(20 100% 46%)", "hsl(10 100% 44%)", "hsl(0 100% 42%)",
                          "hsl(0 100% 42%)", "#6b7280"]


def test_drawing_on_the_board_from_either_side(ui):
    """The parts of board.js that don't depend on the game."""
    def draw(side):
        return ui.page.evaluate("""side => {
            board.orientation(side);
            clearOverlay();
            drawArrow("e2", "e4", { label: "a", color: "red" });
            drawArrow("d2", "e4", { label: "b" }); // would cover the first label
            drawArrow("g1", "f3", { name: "plain" });
            tint("a1", "last");
            const all = (selector) => [...$id("overlay").querySelectorAll(selector)];
            const at = (element, ...names) => names.map((name) => Number(element.getAttribute(name)));
            return {
                starts: all("line").map((line) => at(line, "x1", "y1")),
                corner: at(all(".last")[0], "x", "y"),
                order: all("g").map((group) => group.getAttribute("class")),
                labels: all("text").map((text) => at(text, "x", "y")),
            };
        }""", side)

    white, black = draw("white"), draw("black")
    assert white["starts"] == [[4.5, 6.5], [3.5, 6.5], [6.5, 7.5]]
    assert black["starts"] == [[3.5, 1.5], [4.5, 1.5], [1.5, 0.5]]
    assert (white["corner"], black["corner"]) == ([0, 7], [7, 0])
    for drawn in (white, black):
        # Labels stay on top of every arrow, and don't cover each other.
        assert drawn["order"] == ["arrow", "arrow", "plain", "label", "label"]
        (x1, y1), (x2, y2) = drawn["labels"]
        assert abs(x1 - x2) >= 0.74 or abs(y1 - y2) >= 0.38


def test_opponent_deltas_as_white(world):
    world.popularity.add("", {"e2e4": 100, "f2f3": 60, "h2h4": 50, "a2a4": 40})
    # Neither is in the list of White's moves. h4 is good by its own score.
    world.scores.add("h2h4", 40, {"e7e5": 10})
    found = world.app.test_client().post("/api/options", json={"moves": []}).get_json()
    deltas = {option["uci"]: option["delta"] for option in found}
    assert deltas == {"e2e4": 0, "d2d4": 0, "g1f3": 0, "h2h4": 0.1, "b1c3": 0.3,
                      "f2f3": 0.8, "a2a4": None}
    assert found[-1]["uci"] == "a2a4"


def test_choose_opponent_move(choosing, world):
    world.popularity.add("e2e4", {"e7e5": 150, "b8c6": 50})
    choosing.play("e2e4")
    choosing.page.wait_for_function("options.length > 0")
    texts = choosing.page.locator("#options button").all_text_contents()
    assert texts == ["e5 0 · 75%", "c5 -0.1 · 0%", "Nc6 ? · 25%"]
    labels = choosing.page.locator("#overlay .label text").all_text_contents()
    assert labels == ["0", "-0.1", "?"]
    choosing.page.locator("#overlay .label").first.click()
    choosing.settle(2)
    assert choosing.moves() == ["e2e4", "e7e5"]
    assert world.events("move")[-1]["by"] == "chosen"


def test_stockfish_scores_a_position_without_a_score(choosing, world):
    choosing.play("a2a3")
    choosing.wait_text("#depth", "Waiting for Stockfish")
    choosing.page.wait_for_timeout(200)
    # Only the check of a3, which finds the score too.
    assert [type(search).__name__ for search, _ in world.stockfish.searches] == ["Check"]
    world.stockfish.finish(depth=20, best=chess.Move.from_uci("e2e4"), best_score=20, score=10,
                           delta=10, bad=False)
    choosing.wait_text("#score", "+0.1")
    choosing.play("h7h6")
    choosing.page.wait_for_function("scoring")
    choosing.page.wait_for_timeout(200)
    world.stockfish.progress(depth=9, scores=as_moves({"e2e4": 60}))
    choosing.wait_text("#depth", "depth 9")
    assert choosing.page.text_content("#score") == "+0.6"
    world.stockfish.finish(depth=20, scores=as_moves({"e2e4": 50}))
    choosing.page.wait_for_function("!scoring")
    assert choosing.page.text_content("#score") == "+0.5"
    assert not world.stockfish.searches
    world.build()  # as after a restart
    assert world.judge.saved.position_score(after("a2a3", "h7h6")) == (50, 20)


def test_scoring_reports_errors_and_can_be_tried_again(world):
    board = after("a2a3", "h7h6")
    assert world.judge.find_score(board) == (None, None, False, None)
    world.stockfish.finish(error="crashed")
    assert world.judge.find_score(board) == (None, None, True, "crashed")
    assert world.judge.find_score(board) == (None, None, False, None)
    assert len(world.stockfish.searches) == 1


def test_opponents_last_move_is_described(choosing, world):
    world.popularity.add("e2e4", {"e7e5": 150, "c7c5": 50})
    choosing.play("e2e4")
    assert choosing.page.text_content("#last-move") == ""
    choosing.play("c7c5")
    choosing.wait_text("#last-move", "1... c5: -0.1, played 25% of the time")
    choosing.play("a2a3", "a7a6")  # nothing is known about this one
    choosing.wait_text("#last-move", "2... a6: checking…, too few games")
    # The score after your move, from checking it, and the one after theirs are enough.
    world.stockfish.started = [search for search, _ in world.stockfish.searches]
    while world.stockfish.searches:
        search, _ = world.stockfish.searches[-1]
        if isinstance(search, Check):
            world.stockfish.finish(depth=20, best=chess.Move.from_uci("g1f3"), best_score=30,
                                   score=10, delta=20, bad=False)
        else:
            world.stockfish.finish(depth=20, scores=as_moves({"g1f3": 50}))
        choosing.page.wait_for_timeout(300)
    choosing.wait_text("#last-move", "2... a6: -0.4, too few games")
    assert [e["move"] for e in world.events("verdict")] == ["e2e4", "a2a3"]  # only yours


def test_opponents_move_is_checked_if_no_scores_can_be_combined(world):
    board, move = after("a2a3"), chess.Move.from_uci("a7a6")
    board.clear_stack()  # so the move before it isn't known
    world.scores.add("a2a3 a7a6", 30, {"e2e4": 50})
    assert world.judge.their_delta(board, move) == (None, False)
    best = {"best": chess.Move.from_uci("e7e5"), "best_score": 0, "score": 50, "delta": 50}
    world.stockfish.progress(depth=9, bad=False, **best)
    assert world.judge.their_delta(board, move) == (50, False)
    world.stockfish.finish(depth=20, bad=True, **best)
    assert world.judge.their_delta(board, move) == (50, True)
    assert not world.events("verdict") and not world.stockfish.searches


def test_check_of_opponents_move_is_dropped_when_you_leave(world):
    board, move = after("a2a3"), chess.Move.from_uci("a7a6")
    world.scores.add("a2a3 a7a6", 30, {"e2e4": 50})
    world.judge.look_at(after("a2a3", "a7a6"))
    world.judge.their_delta(board, move)
    assert len(world.stockfish.searches) == 1
    world.judge.look_at(after("a2a3", "a7a6", "e2e4"))
    assert not world.stockfish.searches


def test_no_delta_for_the_opponents_move_if_stockfish_fails(world):
    board, move = after("a2a3"), chess.Move.from_uci("a7a6")
    world.judge.their_delta(board, move)
    world.stockfish.finish(error="crashed")
    assert world.judge.their_delta(board, move) == (None, True)


def test_new_game_turns_green_at_n_and_settings_are_kept(ui, world):
    ready = ui.page.locator("#new.ready")
    for _ in range(3):
        ui.page.click("#n-down")
    assert ui.page.is_disabled("#n-down")
    assert ready.count() == 0
    ui.drag("e2", "e4")
    ui.settle(2)
    assert ready.count() == 1
    ui.page.click("#new")
    ui.settle(0)
    assert ready.count() == 0
    ui.page.check("input[value=black]")
    ui.page.check("#choose")
    ui.page.wait_for_load_state("networkidle")
    assert json.loads((world.folder / "settings.json").read_text()) == {
        "color": "black", "choose": True, "n": 1}
    ui.page.reload()
    ui.settle(0)
    assert ui.page.text_content("#n") == "1"
    assert ui.page.is_checked("#choose") and ui.page.is_checked("input[value=black]")


def test_stats_window(ui, world):
    play(world, "a", "e2e4 e7e5 b1c3")
    play(world, "b", "f2f3")
    stats(world)  # judges them
    ui.page.click("#stats")
    ui.wait_text("#stats-body", "2 lines played")
    rows = ui.page.locator("#stats-body table").first.locator("tr")
    assert rows.nth(1).locator("td").all_text_contents() == [
        "1", "0.40", "0.10", "0.40", "2", "1", "0", "0"]
    assert rows.nth(2).locator("td").all_text_contents() == [
        "2", "0.50", "0.40", "0.10", "1", "0", "0", "0"]
    ui.page.click("#stats-close")
    ui.page.click("#stats")  # opens again
    ui.page.select_option("#stats-color", "black")
    ui.wait_text("#stats-body", "0 lines played")


def test_takeback_goes_one_move_when_choosing(choosing):
    choosing.play("h2h4", "e7e5")
    for button, ply in [("#prev", 1), ("#prev", 0), ("#next", 1), ("#next", 2)]:
        choosing.page.click(button)
        choosing.settle(ply)
    assert choosing.moves() == ["h2h4", "e7e5"]


def test_input_is_ignored_until_the_computer_replies(ui):
    ui.page.evaluate("replyDelay = 300")
    ui.drag("e2", "e4")
    ui.page.wait_for_function("ply === 1 && position !== null")
    assert ui.page.is_enabled("#prev")
    ui.page.keyboard.press("ArrowLeft")
    ui.drag("h7", "h5")
    assert ui.moves() == ["e2e4"]
    ui.settle(2)


def test_redo_without_a_reply_lets_the_computer_move(choosing):
    choosing.play("e2e4")
    choosing.page.click("#prev")
    choosing.settle(0)
    choosing.page.uncheck("#choose")
    choosing.settle(0)
    choosing.page.click("#next")
    choosing.settle(2)


def test_opponent_opens_when_you_play_black(ui, world):
    world.popularity.add("", {"e2e4": 200})
    ui.page.check("input[value=black]")
    ui.settle(1)
    assert ui.page.is_disabled("#prev")


def test_arrow_keys_step_even_after_clicking_a_color(choosing):
    choosing.play("e2e4")
    choosing.page.click("input[value=white]")  # already selected, but now has focus
    choosing.page.keyboard.press("ArrowLeft")
    choosing.settle(0)
    assert choosing.page.is_checked("input[value=white]")
    choosing.page.keyboard.press("ArrowRight")
    choosing.settle(1)


def test_copy_moves(choosing):
    ui = choosing
    assert ui.page.is_disabled("#copy")
    ui.page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    ui.play("e2e4", "e7e5", "g1f3", "g8f6", "f3e5")
    ui.page.click("#copy")
    ui.page.wait_for_function("document.getElementById('copy').textContent === 'Copied'")
    read = "navigator.clipboard.readText()"
    assert ui.page.evaluate(read) == "1. e4 e5 2. Nf3 Nf6 3. Nxe5"
    ui.page.click("#prev")  # taken-back moves aren't copied
    ui.settle(4)
    ui.page.evaluate("copyMoves()")  # like a click, but waits until it's done
    assert ui.page.evaluate(read) == "1. e4 e5 2. Nf3 Nf6"


def test_castling_moves_the_rook(choosing):
    choosing.play("e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5", "e1g1")
    choosing.page.wait_for_function(
        "board.position().f1 === 'wR' && board.position().g1 === 'wK'")


def test_game_over(choosing):
    choosing.play("f2f3", "e7e5", "g2g4", "d8h4")
    choosing.wait_text("#turn", "Game over: checkmate.")
    assert choosing.page.text_content("#score") == "0-1"


# ---- The search queue ----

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


def test_leaving_a_position_drops_what_was_only_for_showing_it(world):
    here, there = after("a2a3"), after("h2h3")
    world.judge.look_at(here)
    world.judge.list_top(here)
    verdict(world, "a2a3", "a7a5")
    world.judge.look_at(there)
    assert [type(search) for search, _ in world.stockfish.searches] == [Check]
    with pytest.raises(RuntimeError):
        world.judge.wait_for_top(here)
    # One that has started is kept, and its scores are saved.
    world.judge.list_top(there)
    world.stockfish.started.append(world.stockfish.searches[-1][0])
    world.judge.look_at(here)
    world.stockfish.finish(depth=20, scores=as_moves({"e7e5": 0, "a7a6": 90}))
    assert world.judge.saved.position_score(there) == (0, 20)


# ---- Real Stockfish, if it's installed ----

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


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider", *sys.argv[1:]]))

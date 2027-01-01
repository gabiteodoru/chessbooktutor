"""Tests for the opponent's moves and the opening explorer."""

import time

import chess

from fakes import FakeResponse, after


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

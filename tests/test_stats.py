"""Tests for the training history and stats."""

import chess

from fakes import after, play, stats
from history import first_tries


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

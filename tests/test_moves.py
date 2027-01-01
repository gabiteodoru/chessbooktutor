"""Tests for reading lists of moves, captures and move names."""

import chess
import pytest

from move_tools import read_moves
from move_words import name_move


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

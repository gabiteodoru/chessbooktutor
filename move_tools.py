"""Small helpers for moves and pieces. Not a script.

Nothing here knows about scores. For a move in words, see move_words.py.
"""

import chess

# The king has no value, since it can't be taken.
VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9,
          chess.KING: 0}


def read_moves(moves):
    """A board after these moves in computer notation, where "0000" is a pass."""
    board = chess.Board()
    for uci in moves:
        move = board.parse_uci(uci)
        if not move and board.is_check():
            raise ValueError("You can't pass while in check")
        board.push(move)
    return board


def piece_lead(board):
    """White's lead in piece values."""
    return sum(VALUES[piece.piece_type] * (1 if piece.color else -1)
               for piece in board.piece_map().values())

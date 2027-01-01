"""Say in words what a move does. Not a script.

Only simple facts that follow from the rules of chess: nothing here asks Stockfish
or knows whether a move is good.

To add a fact, add it to describe_move(). Each is a short phrase that reads well
after the move's name, such as "takes the pawn on e5".
"""

import chess

from move_tools import VALUES


def name_move(board, move):
    """A move that hasn't been played yet, with its number, such as "2... Nc6"."""
    dots = "." if board.turn == chess.WHITE else "..."
    return f"{board.fullmove_number}{dots} {board.san(move) if move else '(pass)'}"


def name_piece(board, square):
    return f"{chess.piece_name(board.piece_type_at(square))} on {chess.square_name(square)}"


def find_targets(after, square):
    """The pieces that the piece on `square`, which has just moved, now attacks.

    Only those worth more than it, or that nothing defends. None if it's pinned, since
    it may not be able to take.
    """
    mover = after.piece_at(square)
    if after.is_pinned(mover.color, square):
        return []
    found = []
    for target in after.attacks(square):
        piece = after.piece_at(target)
        if not piece or piece.color == mover.color or piece.piece_type == chess.KING:
            continue
        worth_more = VALUES[piece.piece_type] > VALUES[mover.piece_type] > 0
        if worth_more or not after.attackers(piece.color, target):
            found.append(target)
    return found


def describe_move(board, move):
    """Return ([fact], [square it attacks]) for a move that hasn't been played yet."""
    if not move:
        return ["does nothing, to show what the other side wants to do"], []
    after = board.copy(stack=False)
    after.push(move)
    facts = []
    if board.is_en_passant(move):
        facts.append("takes a pawn in passing")
    elif board.is_capture(move):
        facts.append(f"takes the {name_piece(board, move.to_square)}")
    if board.is_castling(move):
        facts.append("castles")
    if move.promotion:
        facts.append(f"becomes a {chess.piece_name(move.promotion)}")
    if after.is_checkmate():
        facts.append("checkmate")
    elif after.is_check():
        facts.append("check")
    targets = find_targets(after, move.to_square)
    for square in targets:
        loose = "" if after.attackers(after.turn, square) else "undefended "
        facts.append(f"attacks the {loose}{name_piece(after, square)}")
    takers = {m.from_square for m in after.legal_moves if m.to_square == move.to_square}
    if takers:
        facts.append("can be taken by the "
                     + " or the ".join(name_piece(after, square) for square in sorted(takers)))
    return facts, targets

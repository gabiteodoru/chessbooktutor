"""What scores and deltas are, and how to convert, round and compare them. Not a script.

Scores are centipawns from White's point of view, with mates near 32,000 (see
encode_mate()). Deltas are how far a move is behind the best, in centipawns for the
player who moved, and never negative.

Which saved score to go by is decided in saved_scores.py, not here. The scores index
is the class Scores in position_index.py.
"""

import chess

MATE = 32000
MAX_CP = 20000  # anything beyond this is a mate
CAP = 1000  # beyond 10 pawns, being further ahead makes no difference


def encode_mate(moves):
    """Mate in 3 for White is 31997, and for Black -31997."""
    return MATE - moves if moves > 0 else -MATE - moves


def white_score(score):
    """Turn a score from Stockfish into one of ours."""
    score = score.white()
    if not score.is_mate():
        return score.score()
    # Mate in 0 means the side to move is already mated.
    return encode_mate(score.mate()) if score.mate() else score.score(mate_score=MATE)


def round_score(score):
    """Round centipawns to a tenth of a pawn, halves away from zero. Mates stay exact."""
    if abs(score) > MAX_CP:
        return score
    size = (abs(score) + 5) // 10 * 10
    return size if score > 0 else -size


def score_text(score):
    if score is None:
        return None
    if abs(score) > MAX_CP:
        return f"#{MATE - score}" if score > 0 else f"#-{MATE + score}"
    return f"{round_score(score) / 100:+.1f}"


def get_delta(board, best, score):
    """How much worse `score` is than `best` for the side to move."""
    best, score = (max(-CAP, min(CAP, s)) for s in (best, score))
    return max(0, best - score if board.turn == chess.WHITE else score - best)


def rounded_delta(board, best, score):
    return get_delta(board, round_score(best), round_score(score))


def best_score(board, scores):
    return (max if board.turn == chess.WHITE else min)(scores.values())


def get_deltas(board, scores):
    """{move: delta} within one analysis."""
    top = best_score(board, scores)
    return {move: rounded_delta(board, top, score) for move, score in scores.items()}


def best_first(deltas, most=None):
    return dict(sorted(deltas.items(), key=lambda item: item[1])[:most])

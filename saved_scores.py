"""What saved scores say about moves and positions. Not a script.

They come from the scores index (Lichess) and the live cache (our own Stockfish
results). Nothing here starts a search: judging.py does that when these don't
settle it. Scores are centipawns from White's point of view, and deltas are
centipawns for the player who moved.

Scores are rounded to a tenth of a pawn as they come in, from saved lists or from
Stockfish, because finer differences are mostly noise. Files keep them unrounded.
Deltas from different analyses can be compared, but scores can't: one analysis
often scores the whole position higher.
"""

import json
import threading
from collections import namedtuple

import chess

from position_index import MAX_CP, MATE

# `ranked` means the moves are meant to be the best ones in order, with none
# skipped, though a good one is sometimes missing. `decides` marks a deeper search
# made because sources disagreed, which counts before any other.
Analysis = namedtuple("Analysis", "depth scores ranked source decides", defaults=[False])

LISTED = 8  # most moves "Show top moves" lists
CAP = 1000  # beyond 10 pawns, being further ahead makes no difference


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


class LiveCache:
    """What was looked up or computed while playing. Can be rebuilt.

    Everything found is added to the file. The deepest is used, so a shallower
    result never replaces a deeper one.
    """

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.found = {}  # position -> list of Analysis
        self.games = {}  # position -> {move in computer notation: times played}
        if path.exists():
            for line in path.read_text().splitlines():
                self._add(json.loads(line))

    def _add(self, entry):
        if entry["kind"] == "games":
            self.games[entry["position"], entry["filters"]] = entry["moves"]
        else:
            scores = {chess.Move.from_uci(uci): s for uci, s in entry["scores"].items()}
            self.found.setdefault(entry["position"], []).append(
                Analysis(entry["depth"], scores, entry["ranked"], "Stockfish",
                         entry.get("decides", False)))

    def _save(self, entry):
        with self.lock:
            self._add(entry)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(entry) + "\n")

    def analyses(self, board):
        return list(self.found.get(board.epd(), ()))

    def add_analysis(self, board, depth, scores, ranked, decides=False):
        self._save({"kind": "scores", "source": "Stockfish", "position": board.epd(),
                    "depth": depth, "ranked": ranked, "decides": decides,
                    "scores": {move.uci(): score for move, score in scores.items()}})

    def add_games(self, position, filters, moves):
        self._save({"kind": "games", "source": "explorer", "position": position,
                    "filters": filters, "moves": moves})


class SavedScores:
    """Decides which saved score to go by."""

    def __init__(self, rules, scores, live, history):
        self.good = round(rules["good"] * 100)
        self.close = round(rules["close"] * 100)
        self.min_depth = rules["min_depth"]
        self.scores, self.live, self.history = scores, live, history

    def analyses(self, board, min_depth=0):
        """Everything saved about a position, with rounded scores.

        Searches that settled a disagreement come first, then the deepest.
        """
        found = self.live.analyses(board) + [
            Analysis(depth, moves, True, "Lichess")
            for depth, moves in self.scores.analyses(board)]
        found = sorted((a for a in found if a.depth >= min_depth and a.scores),
                       key=lambda a: (not a.decides, -a.depth))
        return [a._replace(scores={move: round_score(s) for move, s in a.scores.items()})
                for a in found]

    def reach(self, board, analysis):
        """How far behind the best the last listed move is."""
        top = best_score(board, analysis.scores)
        return max(get_delta(board, top, score) for score in analysis.scores.values())

    def settled_delta(self, board, move):
        """Return (delta, depth, source), or None if nothing saved settles it.

        A move missing from a list isn't assumed to be bad, since good ones can be.
        """
        found = self.analyses(board, self.min_depth)
        for a in found:
            if move in a.scores:
                delta = get_delta(board, best_score(board, a.scores), a.scores[move])
                return delta, a.depth, a.source
        # The position after the move may have its own score. That's a different
        # analysis, so only trust it when the answer is clear.
        child = board.copy(stack=False)
        child.push(move)
        after = self.analyses(child, self.min_depth)
        if found and after:
            delta = get_delta(board, best_score(board, found[0].scores),
                              best_score(child, after[0].scores))
            if delta <= self.good - self.close or delta > self.good + 2 * self.close:
                return delta, min(found[0].depth, after[0].depth), after[0].source
        return None

    def position_score(self, board):
        """(score, depth) from the first saved analysis, or (None, None)."""
        found = self.analyses(board)
        return (best_score(board, found[0].scores), found[0].depth) if found else (None, None)

    def move_score(self, board, move):
        """(score, depth) after a move, or (None, None)."""
        child = board.copy(stack=False)
        child.push(move)
        score, depth = self.position_score(child)
        if score is None:
            for a in self.analyses(board):
                if move in a.scores:
                    return a.scores[move], a.depth
        return score, depth

    def line_score(self, board):
        """(score, depth) of a position, or else of the last move in the position
        before it. (None, None) if there's neither."""
        score, depth = self.position_score(board)
        if score is None and board.move_stack:
            before = board.copy()
            score, depth = self.move_score(before, before.pop())
        return score, depth

    def shown_delta(self, board, move):
        """The delta to show on an arrow, or None if there's no score to go by.

        Like settled_delta(), but also uses shallow scores and close calls, since
        Stockfish doesn't check these.
        """
        found = self.analyses(board)
        for a in found:
            if move in a.scores:
                return get_deltas(board, a.scores)[move]
        score, _ = self.move_score(board, move)
        if not found or score is None:
            return None
        return get_delta(board, best_score(board, found[0].scores), score)

    def top_moves(self, board):
        """{move: delta} for the best moves in saved lists, good or not, best first.

        Good moves count even if they aren't in a list. Bad ones that were only
        checked because you played them don't, as better ones may be unknown.
        """
        found = self.good_moves(board)
        for a in self.analyses(board, self.min_depth):
            if a.ranked:
                found |= {move: self.settled_delta(board, move)[0] for move in a.scores}
        return best_first(found, LISTED)

    def good_moves(self, board):
        """{move: delta} for every move known to be good, best first."""
        found = {}
        for a in self.analyses(board, self.min_depth):
            for move in a.scores:
                if move not in found:
                    delta, *_ = self.settled_delta(board, move)
                    if delta <= self.good:
                        found[move] = delta
        # Good moves you've played yourself, unless saved scores now say otherwise.
        for uci, verdict in self.history.verdicts_at(board.epd()).items():
            move, delta = chess.Move.from_uci(uci), round_score(verdict["loss"])
            if delta <= self.good and move not in found and not self.settled_delta(board, move):
                found[move] = delta
        return best_first(found)

    def is_complete(self, board):
        """Whether the saved lists cover every good move."""
        legal = board.legal_moves.count()
        return any(a.ranked and (len(a.scores) >= legal or self.reach(board, a) > self.good)
                   for a in self.analyses(board, self.min_depth))


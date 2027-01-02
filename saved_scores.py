"""What saved scores say about moves and positions. Not a script.

They come from the scores index (Lichess) and the live cache (our own Stockfish
results). Nothing here starts a search: judging.py does that when these don't
settle it. Scores are centipawns from White's point of view, and deltas are
centipawns for the player who moved.

Scores are rounded to a tenth of a pawn as they come in, from saved lists or from
Stockfish, because finer differences are mostly noise. Files keep them unrounded.
Deltas from different analyses can be compared, but scores can't: one analysis
often scores the whole position higher.

HOW A MOVE'S DELTA IS CHOSEN

Expect to rewrite this: the rules come from a few dozen examples. The same step
numbers mark the code here and in judging.py.

Words used below:
  - LC: Lichess's saved analyses. They were made by many people, at different depths
    and probably with different Stockfish versions, so they can contradict each other.
  - SF: our own Stockfish results, saved in the live cache.
  - direct: the move's delta within one analysis of the position before it. Both
    scores come from the same search, so if it scores everything too high, that
    cancels out. But good moves can be missing from the deepest analysis.
  - pair: the best score of the deepest analysis of the position before the move,
    against the best score of the deepest analysis of the position after it. Those
    are two searches, so nothing cancels out, but it works for unlisted moves.

Steps, in saved_scores.py unless it says otherwise:
  1. If SF has scored this move in a search of the position before it, use that, even if
     LC claims to be deeper or the search ran out of time early. With several, one that
     settled the move (step 6) comes first, then the deepest.
     Why: LC's depths don't say which version or settings they came from. And SF's
     scores mostly stop changing around depth 20 (see the README).
  2. Otherwise collect the evidence: one direct delta, from the deepest analysis that
     has the move, and one pair. Either can be missing. A pair is only as deep as the
     shallower of its two analyses.
  3. Go by the deeper of the two, or the direct one if they're equally deep.
     Why: after 1. e4 e5 2. d3 Nc6 3. Nf3, d6 was missing from the deepest LC analysis
     (42). We used to take its direct delta from a depth 24 one, 0.5, when the pair
     (depth 33) said 0.2, and so did SF.
  4. It's a conflict if the two are more than `disagree` apart, or if one is good and
     the other bad. A pair on its own is unclear if it's too near the limit for good
     moves (`close`). Arrows and the opponent use step 3's answer even so.
  5. judging.py: when you play a move that has no evidence, a conflict or an unclear
     pair, SF checks it at the normal depth.
  6. judging.py: an SF result within `disagree` of any of the evidence, or with none
     to compare it with, settles the move. If it agrees with none of it, SF searches
     again, deeper, but only the best move and the disputed ones. That always settles
     them. It happens once per move: results SF already has aren't disputed again.
     Until it's done, step 1 uses the first result.

Known weak spots:
  - Depths from different Stockfish versions aren't really comparable, but step 3
    compares them. The files don't say which version was used.
  - Step 3 trusts a pair that's only slightly deeper, though its two scores don't
    come from the same search.
  - Nothing is noticed when a single wrong score is all there is.
"""

import json
import threading
from collections import namedtuple

import chess

from scores import best_first, best_score, get_delta, round_score

# `ranked` means the moves are meant to be the best ones in order, with none
# skipped, though a good one is sometimes missing. `decides` has the moves that this
# search settled (step 1). `lines` has what Stockfish expects after each move, as
# {move: [moves]}, starting with the move itself. It's empty for Lichess's analyses, and
# for our own from before January 2027.
Analysis = namedtuple("Analysis", "depth scores ranked source decides lines",
                      defaults=[frozenset(), {}])

# One reason to believe a delta (step 2).
Evidence = namedtuple("Evidence", "delta depth source")

LISTED = 8  # most moves "Show top moves" lists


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
            decides = entry.get("decides") or []
            if decides is True:  # older entries settled every move they have
                decides = entry["scores"]
            lines = {chess.Move.from_uci(uci): [chess.Move.from_uci(m) for m in line.split()]
                     for uci, line in entry.get("lines", {}).items()}
            self.found.setdefault(entry["position"], []).append(
                Analysis(entry["depth"], scores, entry["ranked"], "Stockfish",
                         frozenset(chess.Move.from_uci(uci) for uci in decides), lines))

    def _save(self, entry):
        with self.lock:
            self._add(entry)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(entry) + "\n")

    def analyses(self, board):
        return list(self.found.get(board.epd(), ()))

    def add_analysis(self, board, depth, scores, lines, ranked, decides=()):
        self._save({"kind": "scores", "source": "Stockfish", "position": board.epd(),
                    "depth": depth, "ranked": ranked, "decides": [m.uci() for m in decides],
                    "scores": {move.uci(): score for move, score in scores.items()},
                    "lines": {move.uci(): " ".join(m.uci() for m in line)
                              for move, line in lines.items()}})

    def add_games(self, position, filters, moves):
        self._save({"kind": "games", "source": "explorer", "position": position,
                    "filters": filters, "moves": moves})


class SavedScores:
    """Decides which saved score to go by. The steps are at the top of this file."""

    def __init__(self, rules, scores, live, history):
        self.good = round(rules["good"] * 100)
        self.close = round(rules["close"] * 100)
        self.disagree = round(rules["disagree"] * 100)
        self.min_depth = rules["min_depth"]
        self.scores, self.live, self.history = scores, live, history

    def analyses(self, board, min_depth=0):
        """Everything saved about a position, with rounded scores, deepest first.

        `min_depth` is only for LC. An SF search that ran out of time early counts too,
        or asking again would only run it again.
        """
        found = self.live.analyses(board) + [
            Analysis(depth, moves, True, "Lichess")
            for depth, moves in self.scores.analyses(board) if depth >= min_depth]
        found = sorted((a for a in found if a.scores), key=lambda a: -a.depth)
        return [a._replace(scores={move: round_score(s) for move, s in a.scores.items()})
                for a in found]

    def reach(self, board, analysis):
        """How far behind the best the last listed move is."""
        top = best_score(board, analysis.scores)
        return max(get_delta(board, top, score) for score in analysis.scores.values())

    def weigh(self, board, move, min_depth=None):
        """Steps 1-3: what's saved about a move's delta, as [Evidence], most trusted
        first. Empty if there's nothing. Ignores LC analyses below `min_depth`, which
        is normally the one in the settings.

        A move missing from a list isn't assumed to be bad, since good ones can be.
        """
        found = self.analyses(board, self.min_depth if min_depth is None else min_depth)

        def direct(a):
            delta = get_delta(board, best_score(board, a.scores), a.scores[move])
            return Evidence(delta, a.depth, a.source)

        # Step 1. min() takes the first of equals, which is the deepest.
        if ours := [a for a in found if a.source == "Stockfish" and move in a.scores]:
            return [direct(min(ours, key=lambda a: move not in a.decides))]

        # Step 2: the deepest analysis that has the move...
        evidence = [direct(a) for a in found if move in a.scores][:1]
        # ...and the deepest ones before and after it.
        child = board.copy(stack=False)
        child.push(move)
        after = self.analyses(child, self.min_depth if min_depth is None else min_depth)
        if found and after:
            delta = get_delta(board, best_score(board, found[0].scores),
                              best_score(child, after[0].scores))
            source = "Stockfish" if found[0].source == after[0].source == "Stockfish" else "Lichess"
            evidence.append(Evidence(delta, min(found[0].depth, after[0].depth), source))

        # Step 3. Sorting keeps the direct one first if they're equally deep.
        return sorted(evidence, key=lambda e: -e.depth)

    def from_stockfish(self, board, move):
        """Whether our own SF has scored this move (step 1)."""
        return any(move in a.scores for a in self.live.analyses(board))

    def listed_by_stockfish(self, board):
        """Whether our own SF has listed the best moves here."""
        full = min(LISTED, board.legal_moves.count())
        return any(a.ranked and len(a.scores) >= full for a in self.live.analyses(board))

    def is_listed(self, board, move):
        """Whether the move has a direct delta (step 2)."""
        return any(move in a.scores for a in self.analyses(board, self.min_depth))

    def conflicts(self, evidence):
        """Step 4: whether the evidence contradicts itself."""
        deltas = [e.delta for e in evidence]
        return bool(deltas) and (max(deltas) - min(deltas) > self.disagree
                                 or min(deltas) <= self.good < max(deltas))

    def disputed(self, evidence, delta):
        """Step 6: whether a new SF result agrees with none of the evidence."""
        return bool(evidence) and all(abs(delta - e.delta) > self.disagree for e in evidence)

    def settled_delta(self, board, move):
        """Return (delta, depth, source), or None if SF should check the move (step 5)."""
        evidence = self.weigh(board, move)
        if not evidence or self.conflicts(evidence):
            return None
        # Step 4: a pair on its own has to be clearly good or clearly bad.
        delta = evidence[0].delta
        if not self.is_listed(board, move) and self.good - self.close < delta <= self.good + 2 * self.close:
            return None
        return tuple(evidence[0])

    def position_score(self, board):
        """(score, depth) from the deepest saved analysis, or (None, None)."""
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

        Like settled_delta(), but also uses shallow scores, conflicts and close
        calls, since Stockfish doesn't check these.

        If nothing has the position before the move, it makes a rougher pair (step 2):
        the score of the move that led there, often from Stockfish's check of it,
        against the score after this move. `board` needs its moves for that.
        """
        if evidence := self.weigh(board, move, min_depth=0):
            return evidence[0].delta
        before, _ = self.line_score(board)
        child = board.copy(stack=False)
        child.push(move)
        after, _ = self.position_score(child)
        return None if before is None or after is None else get_delta(board, before, after)

    def top_moves(self, board):
        """{move: delta} for the best moves in saved lists, good or not, best first.

        Good moves count even if they aren't in a list. Bad ones that were only
        checked because you played them don't, as better ones may be unknown.

        Once SF has made its own list, moves that only LC has are left out.
        """
        found = self.good_moves(board)
        for a in self.analyses(board, self.min_depth):
            if a.ranked:
                found |= {move: self.weigh(board, move)[0].delta for move in a.scores}
        if self.listed_by_stockfish(board):
            found = {move: delta for move, delta in found.items()
                     if self.from_stockfish(board, move)}
        return best_first(found, LISTED)

    def good_moves(self, board):
        """{move: delta} for every move known to be good, best first."""
        found = {}
        for a in self.analyses(board, self.min_depth):
            for move in a.scores:
                if move not in found:
                    delta = self.weigh(board, move)[0].delta
                    if delta <= self.good:
                        found[move] = delta
        # Good moves you've played yourself, unless saved scores now say otherwise.
        for uci, verdict in self.history.verdicts_at(board.epd()).items():
            move, delta = chess.Move.from_uci(uci), round_score(verdict["loss"])
            if delta > self.good or move in found or self.settled_delta(board, move):
                continue
            if not self.is_listed(board, move):  # if it is, the evidence says it's bad
                found[move] = delta
        return best_first(found)

    def is_complete(self, board):
        """Whether the saved lists cover every good move, or are all we'd get from SF."""
        legal = board.legal_moves.count()
        return self.listed_by_stockfish(board) or any(
            a.ranked and (len(a.scores) >= legal or self.reach(board, a) > self.good)
            for a in self.analyses(board, self.min_depth))


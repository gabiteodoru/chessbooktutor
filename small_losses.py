# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "numpy", "tqdm"]
# ///
"""Test whether several small deltas really add up, or are mostly noise.

Run with: uv run small_losses.py [--seconds 25]
Plays random lines with moves that are popular at 1400-1799, using only the
saved scores. It keeps lines where one side made only good moves (within 0.3 of
the best), and compares two things from that side's point of view:
  - the sum of its small deltas, each taken from the analysis before the move
  - how much its score really changed between the first and last positions, from
    their own analyses
The opponent's deltas also change the score, so a least-squares fit separates
the two. It answers: for each pawn of small deltas, how much is really lost?
About 1 means they're real, and about 0 means they're noise.
"""

import argparse
import random
import time
import tomllib

import chess
import numpy as np
from tqdm import tqdm

from position_index import HERE, Popularity, Scores
from saved_scores import best_score, get_delta

DEEP = 30
START = 2  # plies to skip, so that lines don't all start from the same position


def deepest(scores, board):
    found = [a for a in scores.analyses(board) if a[0] >= DEEP]
    return max(found, key=lambda a: (a[0], len(a[1])))[1] if found else None


def play_line(scores, popularity, bands, plies):
    """Return (score at each ply, delta of each move), or None if one is unknown."""
    board = chess.Board()
    values, deltas = [], []
    for ply in range(START + plies + 1):
        if ply >= START:
            saved = deepest(scores, board)
            if not saved:
                return None
            values.append(best_score(board, saved))
            if ply == START + plies:
                return values, deltas
        moves = popularity.moves(board, bands)
        if ply >= START:  # only moves with a saved score, or most lines are wasted
            moves = {move: count for move, count in moves.items() if move in saved}
        if not moves:
            return None
        move = random.choices(list(moves), moves.values())[0]
        if ply >= START:
            deltas.append(get_delta(board, values[-1], saved[move]))
        board.push(move)


def fit(rows):
    """Pawns really lost per pawn of (your small deltas, the opponent's deltas)."""
    mine, theirs, change = np.array(rows, float).T
    inputs = np.column_stack([mine, theirs, np.ones(len(mine))])
    return np.linalg.lstsq(inputs, change, rcond=None)[0][:2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=25)
    parser.add_argument("--moves", type=int, default=4, help="moves by each side")
    args = parser.parse_args()
    config = tomllib.loads((HERE / "drill_config.toml").read_text())
    good = config["judging"]["good"] * 100
    scores, popularity = Scores(), Popularity()
    found = {}  # one entry per different line and side
    start, tried = time.monotonic(), 0
    with tqdm(total=round(args.seconds), unit="s",
              bar_format="{l_bar}{bar}| {n}/{total}s {postfix}") as bar:
        while (elapsed := time.monotonic() - start) < args.seconds:
            tried += 1
            line = play_line(scores, popularity, config["opponent"]["bands"], 2 * args.moves)
            if line:
                values, deltas = line
                for side in (0, 1):
                    mine, theirs = deltas[side::2], deltas[1 - side::2]
                    if max(mine) <= good and max(theirs) <= 200:
                        sign = 1 if side == 0 else -1  # White moves at ply START
                        change = sign * (values[0] - values[-1])
                        found[side, *values, *deltas] = sum(mine), sum(theirs), change
            bar.set_postfix_str(f"{len(found)} usable")
            bar.update(min(round(elapsed), bar.total) - bar.n)
    rows = list(found.values())
    if len(rows) < 30:
        raise SystemExit(f"Only {len(rows)} usable lines from {tried}. Try more --seconds.")
    mine, theirs = fit(rows)
    samples = [fit(random.choices(rows, k=len(rows)))[0] for _ in range(500)]
    low, high = np.percentile(samples, [2.5, 97.5])
    print(f"\n{len(rows)} lines of {args.moves} moves each, from {tried} tries")
    print(f"Each pawn of small deltas really cost {mine:.2f} (95% range {low:.2f} to {high:.2f})")
    print(f"Each pawn lost by the opponent was really worth {-theirs:.2f}")
    for lowest, highest in ((0, 20), (20, 40), (40, 60), (60, 1000)):
        # Remove the opponent's part, to see your side alone.
        costs = [c - theirs * t for m, t, c in rows if lowest <= m < highest]
        if len(costs) >= 10:
            print(f"  small deltas adding up to {lowest / 100:.1f}-{highest / 100:.1f}: "
                  f"really lost {np.mean(costs) / 100:+.2f} on average ({len(costs)} lines)")


if __name__ == "__main__":
    main()

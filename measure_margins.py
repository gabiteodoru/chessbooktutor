# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "numpy", "tqdm"]
# ///
"""Measure how far off Stockfish's early depths are, to set early_margins.

Run with: uv run measure_margins.py [--minutes 5]
Picks random positions from moves 3-8 of real games, and a random move in each,
from those with a deep saved analysis. Then it checks the move just as the drill
app does, and compares its delta at every depth with the saved one.

"Too high by" is how much worse than it really was a move looked. The margin has
to cover that, or the app would call good moves bad. The saved scores aren't
perfect either, so some of the difference isn't Stockfish's fault.
"""

import argparse
import random
import time
import tomllib
from collections import defaultdict

import chess
import numpy as np
from tqdm import tqdm

from position_index import HERE, Popularity, Scores
from saved_scores import best_score, get_delta
from stockfish import Check, Stockfish

DEEP = 30


class Recorder(Check):
    """A check that keeps the delta at every depth, and when it was reached."""

    def __init__(self, board, move):
        super().__init__(board, move, get_delta, self.record)
        self.start = time.monotonic()
        self.found = {}

    def record(self, depth, delta):
        self.found[depth] = delta, time.monotonic() - self.start
        return False


def random_position(popularity, bands):
    board = chess.Board()
    for _ in range(random.randint(4, 15)):
        moves = popularity.moves(board, bands)
        if not moves:
            break
        board.push(random.choices(list(moves), moves.values())[0])
    return board


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=5)
    args = parser.parse_args()
    config = tomllib.loads((HERE / "drill_config.toml").read_text())
    scores, popularity = Scores(), Popularity()
    stockfish = Stockfish(config["stockfish"])
    errors, times, done = defaultdict(list), defaultdict(list), 0
    seconds = args.minutes * 60
    start = time.monotonic()
    try:
        with tqdm(total=round(seconds), unit="s",
                  bar_format="{l_bar}{bar}| {n}/{total}s {postfix}") as bar:
            while time.monotonic() - start < seconds:
                board = random_position(popularity, config["opponent"]["bands"])
                deep = [a for a in scores.analyses(board) if a[0] >= DEEP and len(a[1]) >= 4]
                if not deep:
                    continue
                saved = max(deep, key=lambda a: a[0])[1]
                move = random.choice(list(saved))
                true_delta = get_delta(board, best_score(board, saved), saved[move])
                check = Recorder(board, move)
                stockfish.submit(check, lambda _: None)
                while not check.done:
                    time.sleep(0.01)
                if check.error:
                    raise SystemExit(f"Stockfish failed: {check.error}")
                done += 1
                for depth, (delta, took) in check.found.items():
                    errors[depth].append(delta - true_delta)
                    times[depth].append(took)
                bar.set_postfix_str(f"{done} positions")
                bar.update(min(round(time.monotonic() - start), bar.total) - bar.n)
    finally:
        stockfish.close()

    print(f"\n{done} positions. Too high by, in pawns:")
    for depth in sorted(errors):
        middle, most, nearly_all = np.percentile(errors[depth], [50, 95, 99]) / 100
        print(f"  depth {depth:2}: half {middle:+.2f}, 95% under {most:+.2f}, "
              f"99% under {nearly_all:+.2f}, usually after {np.median(times[depth]):.1f}s")


if __name__ == "__main__":
    main()

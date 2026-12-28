# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "numpy", "requests", "python-dotenv", "tqdm"]
# ///
"""Measure how much a typical 1400-1799 player loses at each move.

Run with: uv run typical_player.py [--seconds 25]
Writes typical_player.json, which the drill app's stats window shows next to
your own losses. It plays lines where you'd be replaced by a player choosing
moves as often as people at that level do, against the drill app's opponent, and
judges them by the same rules.

Differences from the app: it uses only local data, so there's no opening
explorer or Stockfish, and moves without a saved score are left out. Those get
common from about move 7. Moves that are worse than every listed one count as
the smallest loss they could be, so typical losses come out slightly too low.
"""

import argparse
import json
import random
import time
import tomllib
from collections import defaultdict
from pathlib import Path

import chess
import numpy as np
from tqdm import tqdm

from history import History
from judging import Judge, LiveCache
from opponent import Opponent
from position_index import HERE, Popularity, Scores

MOVES = 8
MIN_TRIES = 30
NOWHERE = Path("/nonexistent")  # so that your own history and cache aren't used


class NoExplorer:
    def moves(self, board):
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=25)
    args = parser.parse_args()
    config = tomllib.loads((HERE / "drill_config.toml").read_text())
    cap, bands = config["stats"]["cap"], config["opponent"]["bands"]
    popularity = Popularity()
    judge = Judge(config, Scores(), LiveCache(NOWHERE), History(NOWHERE), None)
    opponent = Opponent(config, judge, popularity, NoExplorer(), None)

    losses = defaultdict(list)  # (color, move number) -> losses in pawns
    skipped = defaultdict(int)
    start, lines = time.monotonic(), 0
    with tqdm(total=round(args.seconds), unit="s",
              bar_format="{l_bar}{bar}| {n}/{total}s {postfix}") as bar:
        while (elapsed := time.monotonic() - start) < args.seconds:
            color = ("white", "black")[lines % 2]
            lines += 1
            board = chess.Board()
            while board.fullmove_number <= MOVES and not board.is_game_over():
                if (board.turn == chess.WHITE) == (color == "white"):
                    moves = popularity.moves(board, bands)
                    if not moves:
                        break
                    move = random.choices(list(moves), moves.values())[0]
                    if found := judge.saved_loss(board, move):
                        losses[color, board.fullmove_number].append(min(found[0] / 100, cap))
                    else:
                        skipped[board.fullmove_number] += 1
                else:
                    if not opponent.popular(board) and not judge.good_moves(board):
                        break
                    move, _ = opponent.pick(board)
                board.push(move)
            bar.set_postfix_str(f"{lines} lines")
            bar.update(min(round(elapsed), bar.total) - bar.n)

    result = {"lines": lines, "white": [], "black": [], "both": []}
    print(f"\n{lines} lines. Average loss at each move, and in total:")
    total = 0
    for number in range(1, MOVES + 1):
        white, black = losses["white", number], losses["black", number]
        for name, found in (("white", white), ("black", black), ("both", white + black)):
            result[name].append(round(float(np.mean(found)), 3) if len(found) >= MIN_TRIES else None)
        both = white + black
        if len(both) < MIN_TRIES:
            print(f"  move {number}: only {len(both)} tries, so it's left out")
            break
        total += np.mean(both)
        print(f"  move {number}: {np.mean(both):.2f} (give or take "
              f"{2 * np.std(both) / len(both) ** 0.5:.2f}), total {total:.2f}, "
              f"{len(both)} tries, {skipped[number]} without a score")
    (HERE / "typical_player.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()

# /// script
# requires-python = ">=3.11"
# dependencies = ["chess"]
# ///
"""Time how long Stockfish takes to reach each depth, listing different numbers of moves.

Run with: uv run time_depths.py [--depth 20] [--threads 6] [--top 1 8] [--moves "e4 e5"]

Each search starts with an empty memory. Times vary a lot from run to run, so
repeat it. They don't show accuracy: depth 20 with more threads may be a better
depth 20. Close the drill app first, since it competes for the processor.
"""

import argparse
import time

import chess
import chess.engine


def time_search(engine, board, lines, depth):
    """Return {depth: seconds}, printing each depth as it's reached."""
    times, found = {}, {}
    start = time.monotonic()
    # A new `game` clears Stockfish's memory.
    with engine.analysis(board, chess.engine.Limit(depth=depth), multipv=lines,
                         game=object()) as analysis:
        for info in analysis:
            if ("score" not in info or not info.get("pv")
                    or info.get("lowerbound") or info.get("upperbound")):
                continue
            at = info["depth"]
            scores = found.setdefault(at, {})
            scores[info["pv"][0]] = info["score"].white().score(mate_score=32000)
            if len(scores) == lines and at not in times:
                times[at] = time.monotonic() - start
                shown = ", ".join(f"{board.san(move)} {score / 100:+.2f}"
                                  for move, score in scores.items())
                print(f"  depth {at:2}: {times[at]:6.2f}s  {shown}", flush=True)
    return times


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--moves", default="e4 e5 d3 Nc6 Nf3")
    parser.add_argument("--depth", type=int, default=20)
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--hash", type=int, default=256, help="in MB")
    parser.add_argument("--top", type=int, nargs="+", default=[1, 8])
    args = parser.parse_args()
    board = chess.Board()
    for san in args.moves.split():
        board.push_san(san)

    times = {}
    with chess.engine.SimpleEngine.popen_uci("stockfish") as engine:
        engine.configure({"Threads": args.threads, "Hash": args.hash})
        for top in args.top:
            print(f"\nTop {top}, {args.threads} threads:", flush=True)
            lines = min(top, board.legal_moves.count())
            times[top] = time_search(engine, board, lines, args.depth)

    print("\nSeconds to reach each depth:")
    for depth in range(1, args.depth + 1):
        row = [f"top {top}: {times[top][depth]:6.2f}" for top in args.top if depth in times[top]]
        print(f"  depth {depth:2}  {'  '.join(row)}")


if __name__ == "__main__":
    main()

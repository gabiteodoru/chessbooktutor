# /// script
# requires-python = ">=3.11"
# dependencies = ["zstandard"]
# ///
"""How many moves pass before one side is ahead by more than 1.5 pawns?

Run with: uv run advantage_timing.py [--threshold 1.5] [--file PATH]
Reads a compressed Lichess games file directly, which may be cut off at the end.
Only games with saved Stockfish scores count. Prints a summary and writes
advantage_timing.csv, with one row per speed, rating band and move number.

Games are grouped by speed and by the average rating of the two players. Games
that end before anyone is that far ahead count only up to their last move
(a Kaplan-Meier estimate), so short games don't skew the result.
"""

import argparse
import csv
import os
import re
import struct
import time
from collections import Counter, defaultdict
from functools import partial
from multiprocessing import Pool
from pathlib import Path

import zstandard

HERE = Path(__file__).resolve().parent
GAMES = HERE / "data/lichess/games_2026-11_first3GB.pgn.zst"
OUT = HERE / "advantage_timing.csv"
SPEEDS = ["bullet", "blitz", "rapid", "classical"]
BANDS = ["under 1000", "1000-1199", "1200-1399", "1400-1599", "1600-1799",
         "1800-1999", "2000+"]
SHOWN_MOVES = [5, 10, 15, 20, 30]
FIELDS = ["speed", "rating", "move", "games_still_level", "crossed", "share_crossed"]

SEPARATOR = b"\n\n[Event "  # between games
DATE = re.compile(rb'\[UTCDate "([\d.]+)"\]')
EVENT = re.compile(rb'Rated (\w+)', re.I)
ELO = re.compile(rb'\[(?:White|Black)Elo "(\d+)"\]')
COMMENT = re.compile(rb"\{([^}]*)\}")  # one per turn, holding its score and clock
EVAL = re.compile(rb"\[%eval (#?)(-?[\d.]+)")


def find_chunks(path):
    """List (path, offset, size) for the separately compressed chunks in the file.

    A 12-byte label before each chunk gives its compressed size.
    """
    chunks, offset, end = [], 0, path.stat().st_size
    with path.open("rb") as f:
        while offset + 12 <= end:
            f.seek(offset)
            magic, length, size = struct.unpack("<III", f.read(12))
            if (magic, length) != (0x184D2A50, 4):
                raise SystemExit(f"{path.name}: no chunk label at byte {offset}")
            chunks.append((path, offset + 12, size))
            offset += 12 + size
    return chunks


def first_crossing(moves, threshold):
    """Return (move number, crossed), where crossed is False if the game ended first."""
    ply = 0
    for ply, comment in enumerate(COMMENT.finditer(moves), 1):
        score = EVAL.search(comment[1])
        # A forced mate ("#3") counts as being further ahead than any threshold.
        if score and (score[1] or abs(float(score[2])) > threshold):
            return (ply + 1) // 2, True
    return (ply + 1) // 2, False


def band(rating):
    return BANDS[min(max((int(rating) - 800) // 200, 0), len(BANDS) - 1)]


def tally(games, threshold):
    """Count games by (speed, rating band, move number, crossed).

    Returns (all games, those counts, set of dates played).
    """
    counts, dates = Counter(), set()
    for game in games:
        headers, _, moves = game.partition(b"\n\n")
        if date := DATE.search(headers):
            dates.add(date[1].decode())
        if b"[%eval" not in moves:
            continue
        event, elos = EVENT.search(headers), ELO.findall(headers)
        speed = event[1].decode().lower() if event else ""
        if speed not in SPEEDS or len(elos) != 2:
            continue
        rating = (int(elos[0]) + int(elos[1])) / 2
        counts[speed, band(rating), *first_crossing(moves, threshold)] += 1
    return len(games), counts, dates


def work(chunk, threshold):
    """Tally one chunk's complete games. Also return the partial text at each end.

    If no game starts in the chunk, all of its text comes back as the start and
    the end is None.
    """
    path, offset, size = chunk
    with path.open("rb") as f:
        f.seek(offset)
        text = zstandard.ZstdDecompressor().decompressobj().decompress(f.read(size))
    first, *games = text.split(SEPARATOR)
    if not games:
        return first, None, tally([], threshold)
    last = games.pop()
    return first, last, tally(games, threshold)


def survival(crossed, ended):
    """Yield (move, games still level, crossed at this move, share crossed so far)."""
    at_risk = crossed.total() + ended.total()
    level = 1.0
    for move in range(1, max([*crossed, *ended]) + 1):
        if not at_risk:
            break
        level *= 1 - crossed[move] / at_risk
        yield move, at_risk, crossed[move], 1 - level
        at_risk -= crossed[move] + ended[move]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path, default=GAMES)
    parser.add_argument("--threshold", type=float, default=1.5, help="in pawns")
    parser.add_argument("--cores", type=int, default=os.cpu_count())
    args = parser.parse_args()

    chunks = find_chunks(args.file)
    total, counts, dates = 0, Counter(), set()
    start = shown = time.time()

    def add(result):
        nonlocal total
        total += result[0]
        counts.update(result[1])
        dates.update(result[2])

    with Pool(args.cores) as pool:
        # Results arrive in file order, so games split between chunks can be rejoined.
        split_game = b""
        results = pool.imap(partial(work, threshold=args.threshold), chunks)
        for done, (first, last, result) in enumerate(results, 1):
            add(result)
            split_game += first
            if last is not None:
                add(tally(split_game.split(SEPARATOR), args.threshold))
                split_game = last
            if time.time() - shown > 5:
                shown = time.time()
                print(f"  {done / len(chunks):.0%} read, {total:,} games, "
                      f"{shown - start:.0f}s", flush=True)
    # What's left in split_game is the last game, which may be cut off.

    crossed, ended = defaultdict(Counter), defaultdict(Counter)
    for (speed, name, move, did_cross), n in counts.items():
        (crossed if did_cross else ended)[speed, name][move] += n

    print(f"\n{total:,} games read, {counts.total():,} used, in {time.time() - start:.0f}s "
          f"on {args.cores} cores")
    print(f"Played {min(dates)} to {max(dates)}")
    print(f"Share of games where someone has been ahead by more than {args.threshold}, by move:")
    with OUT.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(FIELDS)
        for speed in SPEEDS:
            print(f"\n{speed:12}{'games':>9}{'median':>8}"
                  + "".join(f"{f'by {m}':>7}" for m in SHOWN_MOVES))
            for name in BANDS:
                key = speed, name
                games = crossed[key].total() + ended[key].total()
                if not games:
                    continue
                rows = list(survival(crossed[key], ended[key]))
                writer.writerows([speed, name, m, n, c, f"{s:.4f}"] for m, n, c, s in rows)
                shares = {m: s for m, _, _, s in rows}
                median = next((m for m, s in shares.items() if s >= 0.5), "-")
                print(f"{name:12}{games:>9,}{median:>8}" + "".join(
                    f"{shares[m]:>7.0%}" if m in shares else f"{'-':>7}" for m in SHOWN_MOVES))
    print(f"\nWrote {OUT.name}")


if __name__ == "__main__":
    main()

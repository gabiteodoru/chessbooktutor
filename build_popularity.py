# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "numpy", "tqdm", "zstandard"]
# ///
"""Count how often each move is played in every position up to move 13.

Run with: uv run build_popularity.py [--share 0.05] [--cores N]
Reads rated blitz and rapid games from a compressed Lichess games file, leaving
out games with bots. Counts are kept separately by speed and by the rating of
the player making the move. No position is dropped for being rare.

With --share below 1, only the start of the file is read, and the size and time
for the whole file are estimated. Those results go in a separate folder.

Writes three matching arrays to data/popularity/, sorted by position:
  keys.npy    position_key() of the position
  infos.npy   the move, rating band and speed, packed by pack()
  counts.npy  how many times that happened
"""

import argparse
import math
import re
import shutil
import time
from pathlib import Path

import chess
import numpy as np
from tqdm import tqdm

from lichess_files import GAME_SEPARATOR, find_chunks, map_records
from position_index import HERE, pack_move, position_key

GAMES = HERE / "data/lichess/games_2026-11_first3GB.pgn.zst"
MAX_MOVES = 13  # for each player
SPEEDS = ["blitz", "rapid"]
LOWEST_BAND, BAND_WIDTH, BANDS = 800, 200, 8  # under 1000, 1000-1199, ..., 2200+
PARTS = 64  # the final sort is done in this many pieces, to save memory

EVENT = re.compile(rb'Rated (\w+)', re.I)
WHITE_ELO = re.compile(rb'\[WhiteElo "(\d+)"\]')
BLACK_ELO = re.compile(rb'\[BlackElo "(\d+)"\]')
COMMENT = re.compile(rb"\{[^}]*\}")
AFTER_LAST_MOVE = f" {MAX_MOVES + 1}. ".encode()


def band(rating):
    return min(max((rating - LOWEST_BAND) // BAND_WIDTH, 0), BANDS - 1)


def pack(move, band, speed):
    """Bits 0-14 the move, 16-18 rating band, 19 speed."""
    return pack_move(move) | band << 16 | speed << 19


def parse_game(game):
    """Return (moves as a list of text, (White's band, Black's band), speed), or None."""
    headers, _, text = game.partition(b"\n\n")
    event = EVENT.search(headers)
    speed = event[1].decode().lower() if event else ""
    white, black = WHITE_ELO.search(headers), BLACK_ELO.search(headers)
    if speed not in SPEEDS or not white or not black or b'Title "BOT"' in headers:
        return None
    text = COMMENT.sub(b" ", text.partition(AFTER_LAST_MOVE)[0]).decode()
    moves = [word.rstrip("?!") for word in text.split() if word[0].isalpha()]
    return moves, (band(int(white[1])), band(int(black[1]))), SPEEDS.index(speed)


def combine(keys, infos, counts):
    """Sort by position, adding up the counts of identical entries."""
    if not len(keys):
        return keys, infos, counts
    order = np.lexsort((infos, keys))
    keys, infos, counts = keys[order], infos[order], counts[order]
    is_new = np.r_[True, (keys[1:] != keys[:-1]) | (infos[1:] != infos[:-1])]
    starts = np.flatnonzero(is_new)
    return keys[starts], infos[starts], np.add.reduceat(counts, starts, dtype=np.uint32)


def count_moves(games):
    """Return (games read, games used, combined arrays) for a list of games."""
    parsed = sorted(filter(None, map(parse_game, games)))
    keys, infos = [], []
    # Sorted games share their opening moves with the one before, so only the
    # moves that differ need to be worked out.
    board, line = chess.Board(), []  # line: (move text, position key, move)
    for moves, bands, speed in parsed:
        shared = 0
        while (shared < min(len(line), len(moves))
               and line[shared][0] == moves[shared]):
            shared += 1
        while len(line) > shared:
            board.pop()
            line.pop()
        for san in moves[shared:]:
            key = position_key(board.epd())
            line.append((san, key, board.push_san(san)))
        for ply, (_, key, move) in enumerate(line):
            keys.append(key)
            infos.append(pack(move, bands[ply % 2], speed))
    return len(games), len(parsed), combine(
        np.array(keys, np.uint64), np.array(infos, np.uint32),
        np.ones(len(keys), np.uint32))


def merge(files, desc):
    """Yield combined arrays for one range of keys at a time, in order."""
    sources = [[np.load(f"{file}_{name}.npy", mmap_mode="r")
                for name in ("keys", "infos", "counts")] for file in files]
    edges = np.array([i * (2**64 // PARTS) for i in range(1, PARTS)], np.uint64)
    cuts = [[0, *np.searchsorted(source[0], edges), len(source[0])] for source in sources]
    for part in tqdm(range(PARTS), desc=desc):
        yield combine(*(np.concatenate([source[i][cut[part]:cut[part + 1]]
                                        for source, cut in zip(sources, cuts)])
                        for i in range(3)))


def unique(keys):
    """How many different positions there are in sorted keys."""
    return int(np.count_nonzero(keys[1:] != keys[:-1])) + 1 if len(keys) else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path, default=GAMES)
    parser.add_argument("--share", type=float, default=1.0,
                        help="how much of the file to read, e.g. 0.05")
    parser.add_argument("--cores", type=int, help="default: all")
    args = parser.parse_args()
    if not 0 < args.share <= 1:
        parser.error("--share must be above 0 and at most 1")

    all_chunks = find_chunks(args.file)
    chunks = all_chunks[:max(1, round(len(all_chunks) * args.share))]
    out = HERE / ("data/popularity" if args.share == 1 else "data/popularity_sample")
    temp = out / "temp"
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True)

    start = time.time()
    files, read, used, played = [], 0, 0, 0
    for n_read, n_used, arrays in map_records(
            count_moves, chunks, GAME_SEPARATOR, args.cores):
        read, used, played = read + n_read, used + n_used, played + int(arrays[2].sum())
        files.append(temp / f"{len(files):05}")
        for name, array in zip(("keys", "infos", "counts"), arrays):
            np.save(f"{files[-1]}_{name}.npy", array)

    # A fifth of the data, to see how the number of positions grows.
    fifth = max(1, len(chunks) // 5)
    if args.share < 1 and fifth < len(chunks):
        fifth_positions = fifth_rows = 0
        for keys, _, _ in merge(files[:fifth], "Merging a fifth"):
            fifth_positions += unique(keys)
            fifth_rows += len(keys)

    parts, positions = [], 0
    for arrays in merge(files, "Merging everything"):
        parts.append(arrays)
        positions += unique(arrays[0])
    for i, name in enumerate(("keys", "infos", "counts")):
        np.save(out / f"{name}.npy", np.concatenate([part[i] for part in parts]))
    rows = sum(len(part[0]) for part in parts)
    shutil.rmtree(temp)
    took = time.time() - start

    size = sum((out / f"{name}.npy").stat().st_size for name in ("keys", "infos", "counts"))
    print(f"\n{read:,} games read, {used:,} used, {played:,} moves counted, in {took:.0f}s")
    print(f"{positions:,} different positions, {rows:,} rows, {size / 1e6:,.0f} MB "
          f"in {out.relative_to(HERE)}/")
    if args.share < 1 and fifth < len(chunks):
        step = len(chunks) / fifth
        scale = len(all_chunks) / len(chunks)

        def project(small, large):
            """Extend the growth between a fifth and the whole sample to the full file."""
            return large * scale ** (math.log(large / small) / math.log(step))

        print(f"{fifth_positions:,} positions in the first {fifth} of {len(chunks)} chunks, "
              f"so {step:.1f}x the games gave {positions / fifth_positions:.1f}x the positions")
        print(f"\nWhole file, estimated: {project(fifth_positions, positions) / 1e6:,.0f} million "
              f"positions, {project(fifth_rows, rows) * size / rows / 1e9:.1f} GB, "
              f"about {took * scale / 60:.0f} minutes")


if __name__ == "__main__":
    main()

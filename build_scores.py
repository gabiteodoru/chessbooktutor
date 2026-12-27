# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "numpy", "orjson", "tqdm", "zstandard"]
# ///
"""Turn the Lichess scores file into an index that can be searched instantly.

Run with: uv run build_scores.py [--share 0.01] [--cores N]
Keeps every position, with every saved analysis of it and every move listed
there. Only the continuation after each move is left out. To look up a
position, use Scores in position_index.py.

With --share below 1, only some chunks are read, spread evenly over the file,
and the size and time for the whole file are estimated. Those results go in a
separate folder.

Writes to data/scores/, split into parts by position key. In each part:
  keys.npy    position_key() of each position, sorted
  starts.npy  where each position's rows start, plus the end of the last one
  rows.npy    one row per listed move: move, score, depth and analysis number
"""

import argparse
import os
import shutil
import tempfile
import time
from functools import partial
from itertools import product
from multiprocessing import Pool
from pathlib import Path

import chess
import numpy as np
import orjson

from lichess_files import LINE_SEPARATOR, find_chunks, map_records, progress_bar
from position_index import (HERE, MAX_CP, PART_BITS, PARTS, ROW, SCORES, encode_mate,
                            pack_move, position_key)

FILE = HERE / "data/lichess/lichess_db_eval.jsonl.zst"
EDGES = np.array([i << (64 - PART_BITS) for i in range(1, PARTS)], np.uint64)

# Every move as text -> its number, which is much faster than parsing each one.
MOVES = {move.uci(): pack_move(move) for move in (
    chess.Move(start, end, promotion)
    for start, end in product(chess.SQUARES, repeat=2) if start != end
    for promotion in (None, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN))}
# Lichess writes castling as the king taking its own rook. (row in the FEN, king)
CASTLING = {"e1h1": (7, "K", MOVES["e1g1"]), "e1a1": (7, "K", MOVES["e1c1"]),
            "e8h8": (0, "k", MOVES["e8g8"]), "e8a8": (0, "k", MOVES["e8c8"])}
BLANKS = str.maketrans({str(n): "." * n for n in range(1, 9)})


def move_number(uci, fen):
    """The move as a number, or None if it isn't a valid move."""
    if uci in CASTLING:
        row, king, number = CASTLING[uci]
        if fen.split(" ", 1)[0].split("/")[row].translate(BLANKS)[4] == king:
            return number
    return MOVES.get(uci)


def sort_positions(keys, lengths, rows):
    """Sort by key, moving each position's rows along with it."""
    order = np.argsort(keys, kind="stable")
    old_starts = np.cumsum(lengths, dtype=np.int64) - lengths
    keys, lengths = keys[order], lengths[order]
    new_starts = np.cumsum(lengths, dtype=np.int64) - lengths
    source = np.repeat(old_starts[order] - new_starts, lengths) + np.arange(len(rows))
    return keys, lengths, rows[source]


def read_lines(lines, temp):
    """Save some lines' scores to a temporary file, sorted by key.

    Returns (file, where each part starts in the keys, and in the rows, how many
    moves were left out because they couldn't be read).
    """
    keys, lengths, rows, bad = [], [], [], 0
    for line in lines:
        if not line:
            continue
        data = orjson.loads(line)
        fen, before = data["fen"], len(rows)
        for number, analysis in enumerate(data["evals"]):
            depth = min(analysis["depth"], 255)
            for pv in analysis["pvs"]:
                move = move_number(pv.get("line", "").split(" ", 1)[0], fen)
                if move is None:
                    bad += 1
                    continue
                score = (max(-MAX_CP, min(MAX_CP, pv["cp"])) if "cp" in pv
                         else encode_mate(pv["mate"]))
                rows.append((move, score, depth, number))
        if len(rows) > before:
            keys.append(position_key(fen))
            lengths.append(len(rows) - before)
    keys, lengths, rows = sort_positions(
        np.array(keys, np.uint64), np.array(lengths, np.uint16), np.array(rows, ROW))
    cuts = np.r_[0, np.searchsorted(keys, EDGES), len(keys)]
    row_cuts = np.r_[0, np.cumsum(lengths, dtype=np.int64)][cuts]
    handle, name = tempfile.mkstemp(dir=temp)
    with os.fdopen(handle, "wb") as f:
        for array in (keys, lengths, rows):
            array.tofile(f)
    return name, cuts, row_cuts, bad


def write_part(part, files, folder):
    """Combine one part from all the temporary files. Returns (positions, rows)."""
    keys, lengths, rows = [], [], []
    for name, cuts, row_cuts, _ in files:
        total = int(cuts[-1])
        first, count = int(cuts[part]), int(cuts[part + 1] - cuts[part])
        first_row, row_count = int(row_cuts[part]), int(row_cuts[part + 1] - row_cuts[part])
        with open(name, "rb") as f:
            for arrays, dtype, offset, n in (
                    (keys, np.dtype(np.uint64), first * 8, count),
                    (lengths, np.dtype(np.uint16), total * 8 + first * 2, count),
                    (rows, ROW, total * 10 + first_row * ROW.itemsize, row_count)):
                f.seek(offset)
                arrays.append(np.fromfile(f, dtype, n))
    keys, lengths, rows = sort_positions(*map(np.concatenate, (keys, lengths, rows)))
    starts = np.r_[0, np.cumsum(lengths, dtype=np.int64)].astype(np.uint32)
    for name, array in (("keys", keys), ("starts", starts), ("rows", rows)):
        np.save(folder / f"{part:03}_{name}.npy", array)
    return len(keys), len(rows)


def build(chunks, out, cores=None):
    """Build the index in a folder. Returns (positions, rows, unreadable moves)."""
    # Built next to the final folder, so an interrupted run never leaves half an index.
    partial_out = out.with_name(out.name + "_partial")
    shutil.rmtree(partial_out, ignore_errors=True)
    temp = partial_out / "temp"
    temp.mkdir(parents=True)
    files = list(map_records(partial(read_lines, temp=temp), chunks, LINE_SEPARATOR, cores))
    with Pool(min(cores or os.cpu_count(), 8)) as pool:
        work = partial(write_part, files=files, folder=partial_out)
        sizes = list(progress_bar(pool.imap(work, range(PARTS)), total=PARTS, desc="Merging"))
    shutil.rmtree(temp)
    shutil.rmtree(out, ignore_errors=True)
    partial_out.rename(out)
    return (sum(size[0] for size in sizes), sum(size[1] for size in sizes),
            sum(file[3] for file in files))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path, default=FILE)
    parser.add_argument("--share", type=float, default=1.0,
                        help="how much of the file to read, e.g. 0.01")
    parser.add_argument("--cores", type=int, help="default: all")
    args = parser.parse_args()
    if not 0 < args.share <= 1:
        parser.error("--share must be above 0 and at most 1")

    all_chunks = find_chunks(args.file)
    chunks = all_chunks[::max(1, round(1 / args.share))]
    whole = len(chunks) == len(all_chunks)
    out = SCORES if whole else SCORES.with_name("scores_sample")
    start = time.time()
    positions, rows, bad = build(chunks, out, args.cores)
    took = time.time() - start

    size = sum(file.stat().st_size for file in out.iterdir())
    print(f"\n{positions:,} positions, {rows:,} listed moves, {size / 1e9:.2f} GB "
          f"in {out.relative_to(HERE)}/, in {took:.0f}s")
    if bad:
        print(f"{bad:,} moves left out because they couldn't be read")
    if not whole:
        scale = sum(c[2] for c in all_chunks) / sum(c[2] for c in chunks)
        print(f"\nWhole file, estimated: {positions * scale / 1e6:,.0f} million positions, "
              f"{size * scale / 1e9:.0f} GB (twice that while it runs), "
              f"about {took * scale / 60:.0f} minutes")


if __name__ == "__main__":
    main()

"""Look up positions in the indexes made from the Lichess files.

A library for other scripts, which need chess and numpy in their dependencies.
"""

from collections import defaultdict
from hashlib import blake2b
from pathlib import Path

import chess
import numpy as np

HERE = Path(__file__).resolve().parent
SCORES = HERE / "data/scores"
POPULARITY = HERE / "data/popularity"

# The scores index is split into parts by the top bits of the position's key.
PART_BITS = 8
PARTS = 2**PART_BITS

# One row per move listed in a saved analysis. A position's analyses are
# numbered from 0. Scores are centipawns from White's point of view, and
# forced mates are stored as described in encode_mate().
ROW = np.dtype([("move", "<u2"), ("score", "<i2"), ("depth", "u1"), ("analysis", "u1")])
MATE = 32000
MAX_CP = 20000


def position_key(epd):
    """64-bit number for a position, given as a FEN without move counters."""
    return int.from_bytes(blake2b(epd.encode(), digest_size=8).digest(), "little")


def pack_move(move):
    """Bits 0-5 from, 6-11 to, 12-14 promotion."""
    return move.from_square | move.to_square << 6 | (move.promotion or 0) << 12


def unpack_move(number):
    return chess.Move(number & 63, number >> 6 & 63, (number >> 12 & 7) or None)


def encode_mate(moves):
    """Mate in 3 for White is 31997, and for Black -31997."""
    return MATE - moves if moves > 0 else -MATE - moves


class Scores:
    """The scores index. Files are opened as needed and only partly read."""

    def __init__(self, folder=SCORES):
        self.folder = folder
        self.parts = {}

    def analyses(self, board):
        """Saved analyses of a position, as a list of (depth, {move: score}).

        Two positions could share a key, though it's very unlikely. If any listed
        move is illegal here, the entry is for another position and is ignored.
        """
        key = position_key(board.epd())
        part = key >> (64 - PART_BITS)
        if part not in self.parts:
            self.parts[part] = [np.load(self.folder / f"{part:03}_{name}.npy", mmap_mode="r")
                                for name in ("keys", "starts", "rows")]
        keys, starts, rows = self.parts[part]
        i = int(np.searchsorted(keys, np.uint64(key)))
        if i == len(keys) or keys[i] != key:
            return []
        found = defaultdict(dict)
        for move, score, depth, analysis in rows[starts[i]:starts[i + 1]].tolist():
            move = unpack_move(move)
            if not board.is_legal(move):
                return []
            found[analysis, depth][move] = score
        return [(depth, moves) for (_, depth), moves in found.items()]


class Popularity:
    """The popularity index: how often each move was played in a position."""

    def __init__(self, folder=POPULARITY):
        self.keys, self.infos, self.counts = (
            np.load(folder / f"{name}.npy", mmap_mode="r")
            for name in ("keys", "infos", "counts"))

    def moves(self, board, bands):
        """{move: times played} by players in these rating bands.

        Bands are numbered as in build_popularity.py: 3 is 1400-1599. As with
        scores, an entry with an illegal move belongs to another position.
        """
        key = np.uint64(position_key(board.epd()))
        start = int(np.searchsorted(self.keys, key))
        end = int(np.searchsorted(self.keys, key, side="right"))
        found = defaultdict(int)
        for info, count in zip(self.infos[start:end].tolist(), self.counts[start:end].tolist()):
            move = unpack_move(info & 0x7FFF)
            if not board.is_legal(move):
                return {}
            if info >> 16 & 7 in bands:
                found[move] += count
        return dict(found)

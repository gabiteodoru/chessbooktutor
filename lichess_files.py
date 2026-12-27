"""Read the compressed Lichess files on several cores, with a progress bar.

A library for other scripts, which need zstandard and tqdm in their dependencies.
Each file is a series of separately compressed chunks, and may be cut off at the end.
"""

import os
import struct
from functools import partial
from multiprocessing import Pool

import zstandard
from tqdm import tqdm

LABEL = 12  # bytes before each chunk, giving its compressed size
GAME_SEPARATOR = b"\n\n[Event "  # every game but the first loses its "[Event "
LINE_SEPARATOR = b"\n"


def progress_bar(*args, **kwargs):
    """A tqdm bar for work spread over several cores. Takes the same arguments.

    Results from several processes arrive in bursts, and tqdm normally bases the
    time left on recent speed, so its estimate would jump around. smoothing=0
    uses the average speed since the start instead.
    """
    return tqdm(*args, smoothing=0, **kwargs)


def find_chunks(path):
    """List (path, offset, size) for each chunk."""
    chunks, offset, end = [], 0, path.stat().st_size
    with path.open("rb") as f:
        while offset + LABEL <= end:
            f.seek(offset)
            magic, length, size = struct.unpack("<III", f.read(LABEL))
            if (magic, length) != (0x184D2A50, 4):
                raise SystemExit(f"{path.name}: no chunk label at byte {offset}")
            chunks.append((path, offset + LABEL, size))
            offset += LABEL + size
    return chunks


def _run(chunk, work, separator):
    """Apply work to a chunk's complete records. Also return the partial text at each end.

    If no record starts in the chunk, all of its text comes back as the start and
    the end is None.
    """
    path, offset, size = chunk
    with path.open("rb") as f:
        f.seek(offset)
        text = zstandard.ZstdDecompressor().decompressobj().decompress(f.read(size))
    first, *records = text.split(separator)
    last = records.pop() if records else None
    return first, last, work(records)


def map_records(work, chunks, separator, cores=None):
    """Yield work(records) for each chunk in order, showing a progress bar.

    records is a list of games or lines, as bytes. work must be a top-level
    function (or a partial of one) so it can be sent to the other processes.
    Records split between chunks are rejoined and come last, as one extra result.
    The very last one is left out, because it may be cut off. Chunks may be
    skipped, which also leaves out the records cut in half by the gaps.
    """
    split_records = []
    pending = b""  # the start of a split record, or None if we don't have it
    expected = LABEL  # where the next chunk begins if none are skipped
    size = sum(chunk[2] for chunk in chunks)
    with (Pool(cores or os.cpu_count()) as pool,
          progress_bar(total=size, unit="B", unit_scale=True, desc="Reading") as bar):
        results = pool.imap(partial(_run, work=work, separator=separator), chunks)
        for (_, offset, length), (first, last, result) in zip(chunks, results):
            if offset != expected:
                pending = None
            if pending is not None:
                pending += first
            if last is not None:
                if pending is not None:
                    split_records += pending.split(separator)
                pending = last
            expected = offset + length + LABEL
            yield result
            bar.update(length)
    yield work(split_records)

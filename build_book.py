# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "requests", "python-dotenv"]
# ///
"""Build a small opening book to memorize: one reply to each likely position.

Run with: uv run build_book.py
Settings, including the rule for choosing your move, are in builder_config.toml.
Writes white.csv and black.csv, one row per position where it's your move,
and white_notes.txt and black_notes.txt, listing where the book may be incomplete.

API responses are saved in cache.jsonl along with the request settings. The
same config and cache always give the same book. Deleting the cache fetches
fresh data, which may differ because Lichess updates its scores and games.
"""

import csv
import tomllib

import chess

from lichess_api import HERE, Lichess, centipawns

CONFIG = HERE / "builder_config.toml"
SCORE_RULES = ("top_n", "single", "average")
FIELDS = ["moves", "reply", "score", "also_good", "reach_pct", "opening"]


def count(entry):
    return entry["white"] + entry["draws"] + entry["black"]


def log(line, message):
    """Print progress for one position, indented by how deep it is."""
    print(f"{'  ' * len(line)}{' '.join(line) or '(start)'}: {message}", flush=True)


def listing(board, scores):
    """Moves with their scores in pawns, e.g. 'e5 +0.22, c5 +0.30'."""
    return ", ".join(f"{board.san(m)} {s / 100:+.2f}" for m, s in scores.items())


def score_candidates(lichess, board, pvs, within=None):
    """Return {move: White's score in centipawns} using the configured rule.

    pvs are the lines from a multi-move analysis. With `within`, moves further
    than that behind the best line are skipped before any more requests.
    """
    rule = lichess.config["my_move"]["score"]
    sign = 1 if board.turn == chess.WHITE else -1
    best = max((centipawns(pv) * sign for pv in pvs), default=0)
    scores = {}
    for pv in pvs:
        move = board.parse_uci(pv["moves"].split()[0])
        top_n = centipawns(pv)
        if within is not None and best - top_n * sign > within:
            continue
        if rule == "top_n":
            scores[move] = top_n
            continue
        child = board.copy()
        child.push(move)
        single = lichess.evals(child, 1)
        if not single:
            continue  # can't apply the rule, so don't consider this move
        single = centipawns(single["pvs"][0])
        scores[move] = single if rule == "single" else (top_n + single) / 2
    return scores


def choose_reply(lichess, board):
    """Return (move, White's score in centipawns, tied moves), or None.

    Moves within tie_margin of the best are tied. Ties go to the most-played
    move, then the higher score, then alphabetical order.
    """
    result = lichess.evals(board, lichess.config["my_move"]["top_n"])
    scores = score_candidates(lichess, board, result["pvs"] if result else [])
    if not scores:
        return None
    sign = 1 if board.turn == chess.WHITE else -1
    best = max(score * sign for score in scores.values())
    margin = lichess.config["my_move"]["tie_margin"]
    gaps = {move: best - score * sign for move, score in scores.items()}
    tied = [move for move, gap in gaps.items() if gap == 0 or gap < margin]
    played = {m["san"]: count(m) for m in lichess.games(board)["moves"]}
    tied.sort(key=lambda m: (-played.get(board.san(m), 0), gaps[m], m.uci()))
    return tied[0], scores[tied[0]], [board.san(m) for m in tied[1:]]


def opponent_moves(lichess, board, line, notes):
    """The opponent's moves within `margin` of their best, best first.

    Popularity plays no part. Anything that could make the list incomplete is
    added to notes.
    """
    opponent = lichess.config["opponent"]
    margin, wanted = opponent["margin"], opponent["candidates"]

    def note(message):
        log(line, f"  NOTE: {message}")
        notes.append(f"{' '.join(line) or '(start)'}: {message}")

    log(line, f"opponent to move, asking for their top {wanted}")
    result = lichess.evals(board, wanted)
    if not result:
        result = lichess.evals(board, lichess.config["my_move"]["top_n"])
        if not result:
            note("no analysis, line ends here")
            return []
        note(f"no top {wanted} analysis, used fewer moves")
    pvs = result["pvs"]
    sign = 1 if board.turn == chess.WHITE else -1
    best = max(centipawns(pv) * sign for pv in pvs)
    close = sum(best - centipawns(pv) * sign <= margin for pv in pvs)
    log(line, f"  got {len(pvs)} moves, {close} within {margin / 100:.2f}; "
              "scoring each of those on its own")
    if close == len(pvs) < board.legal_moves.count():
        note(f"all {close} returned moves are within the margin, there may be more")
    scores = score_candidates(lichess, board, pvs, within=margin)
    if len(scores) < close:
        note(f"{close - len(scores)} moves dropped, no single score")
    if not scores:
        return []
    best = max(score * sign for score in scores.values())
    kept = {move: score for move, score in
            sorted(scores.items(), key=lambda x: (-x[1] * sign, x[0].uci()))
            if best - score * sign <= margin}
    log(line, f"  keeping {len(kept)} replies: {listing(board, kept)}")
    return list(kept)


def build(lichess, color):
    rows, missing, notes = [], [], []
    max_moves = lichess.config["book"]["my_moves"]

    def visit(board, line, reach, my_moves):
        if board.turn != color:
            games = lichess.games(board)
            total = count(games)
            played = {m["san"]: count(m) for m in games["moves"]}
            for move in opponent_moves(lichess, board, line, notes):
                san = board.san(move)
                # Only for information: popularity doesn't decide what's kept.
                share = played.get(san, 0) / total if total else 0
                child = board.copy()
                child.push(move)
                visit(child, line + [san], reach * share, my_moves)
            return

        reply = choose_reply(lichess, board)
        if reply is None:
            log(line, "no analysis for your move, line ends here")
            missing.append(" ".join(line))
            return
        move, score, also_good = reply
        san = board.san(move)
        log(line, f"your move {my_moves + 1} of {max_moves}: {san} ({score / 100:+.2f}), "
                  f"{len(also_good)} others tied; {len(rows) + 1} positions so far, "
                  f"{lichess.fetched} new requests")
        opening = lichess.games(board).get("opening") or {}
        rows.append({
            "moves": " ".join(line),
            "reply": san,
            "score": f"{score / 100:.3f}",
            "also_good": " ".join(also_good),
            # Significant digits, so rare lines don't round to 0 (drill.py divides by this).
            "reach_pct": f"{reach * 100:.6g}",
            "opening": opening.get("name", ""),
        })
        if my_moves + 1 < max_moves:
            child = board.copy()
            child.push(move)
            visit(child, line + [san], reach, my_moves + 1)

    visit(chess.Board(), [], 1.0, 0)
    return rows, missing, notes


def load_config():
    config = tomllib.loads(CONFIG.read_text())
    if config["my_move"]["score"] not in SCORE_RULES:
        raise SystemExit(f"builder_config.toml: score must be one of {', '.join(SCORE_RULES)}")
    return config


def main():
    lichess = Lichess(load_config())
    for name, color in [("white", chess.WHITE), ("black", chess.BLACK)]:
        print(f"\n=== Building the {name} book ===", flush=True)
        rows, missing, notes = build(lichess, color)
        with (HERE / f"{name}.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        print(f"{name}.csv: {len(rows)} positions, {len(missing)} without a cloud eval")
        for line in missing:
            print(f"  no eval: {line}")
        for note in notes:
            print(f"  {note}")
        report = [f"no eval: {line}" for line in missing] + notes
        (HERE / f"{name}_notes.txt").write_text("".join(f"{r}\n" for r in report))
    print(f"{lichess.fetched} new API responses; the rest came from the cache")


if __name__ == "__main__":
    main()

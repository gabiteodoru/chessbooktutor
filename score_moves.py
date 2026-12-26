# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "requests", "python-dotenv"]
# ///
"""Score each shortlisted move two ways, to see where the two disagree.

Run with: uv run score_moves.py (after build_book.py)
Reads white.csv and black.csv. Writes move_scores.csv, one row per move in
`reply` or `also_good`:
- top_n_score: from the one request that compared the top N moves
- single_score: from a separate request for the position after the move
Scores are in pawns from White's point of view, so lower is better for Black.
Uses the settings in builder_config.toml and the responses in cache.jsonl.
"""

import csv

import chess

from build_book import HERE, Lichess, load_config

OUTPUT = HERE / "move_scores.csv"
FIELDS = ["color", "moves", "move", "is_reply",
          "top_n_score", "top_n_depth", "single_score", "single_depth"]


def pawns(pv):
    """Format a score in pawns, or as #N for a forced mate."""
    return f"#{pv['mate']}" if "mate" in pv else f"{pv['cp'] / 100:.2f}"


def main():
    lichess = Lichess(load_config())
    rows = []
    for color in ("white", "black"):
        with (HERE / f"{color}.csv").open(newline="") as f:
            book = list(csv.DictReader(f))
        for entry in book:
            board = chess.Board()
            for san in entry["moves"].split():
                board.push_san(san)
            top_n = lichess.evals(board, lichess.config["my_move"]["top_n"])
            top_n_pvs = {board.parse_uci(pv["moves"].split()[0]): pv
                        for pv in top_n["pvs"]}

            for san in [entry["reply"], *entry["also_good"].split()]:
                move = board.parse_san(san)
                child = board.copy()
                child.push(move)
                single = lichess.evals(child, 1)
                rows.append({
                    "color": color,
                    "moves": entry["moves"],
                    "move": san,
                    "is_reply": "yes" if san == entry["reply"] else "no",
                    "top_n_score": pawns(top_n_pvs[move]),
                    "top_n_depth": top_n["depth"],
                    "single_score": pawns(single["pvs"][0]) if single else "",
                    "single_depth": single["depth"] if single else "",
                })

    with OUTPUT.open("w", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    missing = sum(row["single_score"] == "" for row in rows)
    print(f"Wrote {len(rows)} rows to {OUTPUT.name} ({missing} without a single score)")


if __name__ == "__main__":
    main()

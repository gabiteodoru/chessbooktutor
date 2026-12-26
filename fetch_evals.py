# /// script
# requires-python = ">=3.10"
# dependencies = ["chess", "requests", "python-dotenv"]
# ///
"""Score every position in some common openings using Lichess cloud evals.

Run with: uv run fetch_evals.py
Writes opening_evals.csv, one row per position. Scores are from White's
point of view, in pawns (+0.30 = White is slightly better).
"""

import csv
import os
import time
from pathlib import Path

import chess
import requests
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "opening_evals.csv"
API_URL = "https://lichess.org/api/cloud-eval"

# Each line is 5 full moves (10 half-moves).
OPENINGS = {
    "Ruy Lopez, Closed": "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7",
    "Italian, Giuoco Pianissimo": "e4 e5 Nf3 Nc6 Bc4 Bc5 c3 Nf6 d3 d6",
    "Scotch Game, Classical": "e4 e5 Nf3 Nc6 d4 exd4 Nxd4 Bc5 Be3 Qf6",
    "Sicilian, Najdorf": "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6",
    "French, Winawer": "e4 e6 d4 d5 Nc3 Bb4 e5 c5 a3 Bxc3+",
    "Caro-Kann, Classical": "e4 c6 d4 d5 Nc3 dxe4 Nxe4 Bf5 Ng3 Bg6",
    "Queen's Gambit Declined": "d4 d5 c4 e6 Nc3 Nf6 Bg5 Be7 e3 O-O",
    "Slav Defense": "d4 d5 c4 c6 Nf3 Nf6 Nc3 dxc4 a4 Bf5",
    "King's Indian, Classical": "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O",
    "London System": "d4 d5 Bf4 Nf6 e3 c5 c3 Nc6 Nd2 e6",
}

FIELDS = ["opening", "ply", "moves", "score", "mate", "depth", "fen"]


def fetch_eval(session, fen):
    """Return the Lichess eval for a FEN, or None if it isn't in their cache."""
    for _ in range(3):
        resp = session.get(API_URL, params={"fen": fen}, timeout=20)
        if resp.status_code == 429:
            print("Rate limited; waiting 60s as Lichess asks...")
            time.sleep(60)
            continue
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError("Still rate limited after 3 attempts; try again later")


def main():
    load_dotenv(HERE / ".env")
    session = requests.Session()
    if token := os.getenv("LICHESS_TOKEN"):
        session.headers["Authorization"] = f"Bearer {token}"

    cache = {}  # openings share early positions, so only fetch each once
    rows = []
    for name, line in OPENINGS.items():
        print(name)
        board = chess.Board()
        moves = ""
        for san in line.split():
            if board.turn == chess.WHITE:
                moves += f" {board.fullmove_number}."
            moves = f"{moves} {san}".strip()
            board.push_san(san)

            fen = board.fen()
            if fen not in cache:
                cache[fen] = fetch_eval(session, fen)
                time.sleep(0.1)
            result = cache[fen]
            best = result["pvs"][0] if result else {}
            rows.append({
                "opening": name,
                "ply": board.ply(),
                "moves": moves,
                "score": f"{best['cp'] / 100:.2f}" if "cp" in best else "",
                "mate": best.get("mate", ""),
                "depth": result["depth"] if result else "",
                "fen": fen,
            })

    with OUTPUT.open("w", newline="") as f:
        writer = csv.DictWriter(f, FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    missing = sum(result is None for result in cache.values())
    print(f"Wrote {len(rows)} rows to {OUTPUT.name} "
          f"({len(cache)} unique positions, {missing} without a cloud eval)")


if __name__ == "__main__":
    main()

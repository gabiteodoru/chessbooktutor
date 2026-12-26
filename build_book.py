# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "requests", "python-dotenv"]
# ///
"""Build a small opening book to memorize: one reply to each likely position.

Run with: uv run build_book.py
Settings, including the rule for choosing your move, are in builder_config.toml.
Writes white.csv and black.csv, one row per position where it's your move.

API responses are saved in cache.jsonl along with the request settings. The
same config and cache always give the same book. Deleting the cache fetches
fresh data, which may differ because Lichess updates its scores and games.
"""

import csv
import json
import os
import time
import tomllib
from pathlib import Path

import chess
import requests
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache.jsonl"
CONFIG = HERE / "builder_config.toml"
EVAL_URL = "https://lichess.org/api/cloud-eval"
GAMES_URL = "https://explorer.lichess.ovh/lichess"
SCORE_RULES = ("top_n", "single", "average")
MATE = 100_000  # centipawns; ranks any forced mate above any normal score
FIELDS = ["moves", "reply", "score", "also_good", "reach_pct", "opening"]


def cache_key(kind, params, position):
    return kind, json.dumps(params, sort_keys=True), position


class Lichess:
    def __init__(self, config):
        self.config = config
        self.fetched = 0
        load_dotenv(HERE / ".env")
        self.session = requests.Session()
        if token := os.getenv("LICHESS_TOKEN"):
            self.session.headers["Authorization"] = f"Bearer {token}"
        self.cache = {}
        if CACHE.exists():
            for line in CACHE.read_text().splitlines():
                entry = json.loads(line)
                key = cache_key(entry["kind"], entry["params"], entry["position"])
                self.cache[key] = entry["data"]

    def get(self, kind, url, board, **params):
        """Fetch JSON for a position, or None if Lichess doesn't have it."""
        position = board.epd()  # FEN without move counters, so transpositions match
        key = cache_key(kind, params, position)
        if key in self.cache:
            return self.cache[key]
        for _ in range(3):
            resp = self.session.get(
                url, params={"fen": f"{position} 0 1", **params}, timeout=30)
            if resp.status_code != 429:
                break
            print(f"HTTP 429 from {url}: {resp.text[:200]!r}; waiting 60s...")
            time.sleep(60)
        else:
            raise RuntimeError("Still rate limited after 3 attempts; try again later")
        if resp.status_code == 404:
            data = None
        else:
            resp.raise_for_status()
            data = resp.json()
        self.cache[key] = data
        self.fetched += 1
        with CACHE.open("a") as f:
            f.write(json.dumps({"kind": kind, "params": params,
                                "position": position, "data": data}) + "\n")
        time.sleep(0.1)
        return data

    def evals(self, board, lines):
        return self.get("eval", EVAL_URL, board, multiPv=lines)

    def games(self, board):
        opponent = self.config["opponent"]
        return self.get("games", GAMES_URL, board, ratings=opponent["ratings"],
                        speeds=opponent["speeds"], moves=30, topGames=0, recentGames=0)


def count(entry):
    return entry["white"] + entry["draws"] + entry["black"]


def centipawns(pv):
    """White's score for one line of analysis, with mates as huge values."""
    if "mate" in pv:
        return MATE - pv["mate"] if pv["mate"] > 0 else -MATE - pv["mate"]
    return pv["cp"]


def score_candidates(lichess, board):
    """Return {move: White's score in centipawns} using the configured rule."""
    rule = lichess.config["my_move"]["score"]
    result = lichess.evals(board, lichess.config["my_move"]["top_n"])
    scores = {}
    for pv in result["pvs"] if result else []:
        move = board.parse_uci(pv["moves"].split()[0])
        top_n = centipawns(pv)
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
    scores = score_candidates(lichess, board)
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


def build(lichess, color):
    rows, missing = [], []
    min_reach = lichess.config["opponent"]["min_reach"]
    max_moves = lichess.config["book"]["my_moves"]

    def visit(board, line, reach, my_moves):
        if board.turn != color:
            games = lichess.games(board)
            total = count(games)
            for entry in games["moves"]:
                next_reach = reach * count(entry) / total
                if next_reach >= min_reach:
                    child = board.copy()
                    child.push_san(entry["san"])
                    visit(child, line + [entry["san"]], next_reach, my_moves)
            return

        reply = choose_reply(lichess, board)
        if reply is None:
            missing.append(" ".join(line))
            return
        move, score, also_good = reply
        san = board.san(move)
        opening = lichess.games(board).get("opening") or {}
        rows.append({
            "moves": " ".join(line),
            "reply": san,
            "score": f"{score / 100:.3f}",
            "also_good": " ".join(also_good),
            "reach_pct": f"{reach * 100:.1f}",
            "opening": opening.get("name", ""),
        })
        if my_moves + 1 < max_moves:
            child = board.copy()
            child.push(move)
            visit(child, line + [san], reach, my_moves + 1)

    visit(chess.Board(), [], 1.0, 0)
    return rows, missing


def load_config():
    config = tomllib.loads(CONFIG.read_text())
    if config["my_move"]["score"] not in SCORE_RULES:
        raise SystemExit(f"builder_config.toml: score must be one of {', '.join(SCORE_RULES)}")
    return config


def main():
    lichess = Lichess(load_config())
    for name, color in [("white", chess.WHITE), ("black", chess.BLACK)]:
        rows, missing = build(lichess, color)
        with (HERE / f"{name}.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        print(f"{name}.csv: {len(rows)} positions, {len(missing)} without a cloud eval")
        for line in missing:
            print(f"  no eval: {line}")
    print(f"{lichess.fetched} new API responses; the rest came from the cache")


if __name__ == "__main__":
    main()

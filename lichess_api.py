"""Lichess requests and their cache, shared by build_book.py and drill.py.

Not a script. Anything importing this needs chess, requests and python-dotenv.
"""

import json
import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache.jsonl"
EVAL_URL = "https://lichess.org/api/cloud-eval"
GAMES_URL = "https://explorer.lichess.ovh/lichess"
MATE = 100_000  # centipawns; ranks any forced mate above any normal score


def cache_key(kind, params, position):
    return kind, json.dumps(params, sort_keys=True), position


def error_text(resp):
    """What Lichess said, without HTML tags."""
    return " ".join(re.sub(r"<[^>]*>", " ", resp.text).split())[:200]


class Lichess:
    def __init__(self, config=None, attempts=3):
        self.config = config  # builder settings; only games() needs them
        self.attempts = attempts  # tries per request when rate limited, 60s apart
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
        for attempt in range(1, self.attempts + 1):
            resp = self.session.get(
                url, params={"fen": f"{position} 0 1", **params}, timeout=30)
            if resp.status_code != 429:
                break
            moves = board.root().variation_san(board.move_stack) or "(start)"
            print(f"HTTP 429 for {kind} after {moves} "
                  f"(attempt {attempt} of {self.attempts}), from {url}: {error_text(resp)!r}")
            if attempt < self.attempts:
                print("Waiting 60s...")
                time.sleep(60)
        else:
            raise RuntimeError("Rate limited by Lichess; try again later")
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


def centipawns(pv):
    """White's score for one line of analysis, with mates as huge values."""
    if "mate" in pv:
        return MATE - pv["mate"] if pv["mate"] > 0 else -MATE - pv["mate"]
    return pv["cp"]
